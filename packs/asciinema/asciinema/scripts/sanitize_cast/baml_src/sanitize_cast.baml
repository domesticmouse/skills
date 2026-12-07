const SAFE_ENV_KEYS: string[] = ["TERM", "SHELL"];
// Matches Linux/systemd OSC 3008 and OSC 7 metadata escape sequences terminated by BEL or ST.
const OSC_CONTEXT_PATTERN = "\\x1b\\](?:3008|7);[^\\x07\\x1b]*(?:\\x07|\\x1b\\\\)";

class CastError {
    message: string,

    implements baml.ToString {
        function to_string(self) -> string {
            self.message
        }
    }
}

class SanitizeOptions {
    strip_stdin: bool,
    scrub_env: bool,
    strip_osc: bool,
}

class SanitizeResult {
    output_text: string,
    stripped_stdin_count: int,
    stripped_osc_count: int,
    redacted_occurrences: int,
}

class RunSanitize {
    input_path: string,
    output_path: string,
    cli_patterns: string[],
    redact_file: string?,
    options: SanitizeOptions,
}

class ShowHelp {}

type CliAction = ShowHelp | RunSanitize;

function compile_regex(pattern: string) -> baml.regex.Regex {
    baml.regex.new(pattern) catch (e) {
        baml.regex.Error => baml.sys.panic(`invalid static regex '${pattern}': ${e.message}`),
    }
}

function add_redact_entry(patterns: map<string, string>, raw_entry: string) -> void {
    let eq = raw_entry.index_of("=");
    if (eq != null) {
        let key = raw_entry.slice(0, eq);
        let val = raw_entry.slice(eq + 1, raw_entry.length());
        patterns.set(key, val);
    } else {
        patterns.set(raw_entry, "[REDACTED]");
    }
}

function parse_redact_entries(
    cli_patterns: string[],
    file_content: string?,
) -> map<string, string> {
    let patterns: map<string, string> = {};
    for (let item in cli_patterns) {
        add_redact_entry(patterns, item);
    }
    if (file_content != null) {
        for (let raw_line in file_content.split("\n")) {
            let target = raw_line.trim();
            if (target && !target.starts_with("#")) {
                add_redact_entry(patterns, target);
            }
        }
    }
    patterns
}

function count_substring(haystack: string, needle: string) -> int {
    if (!needle) {
        return 0;
    }
    let count = 0;
    let pos = 0;
    let step = needle.length();
    while (pos <= haystack.length() - step) {
        let idx = haystack.slice(pos, haystack.length()).index_of(needle);
        if (idx == null) {
            break;
        }
        count += 1;
        pos += idx + step;
    }
    count
}

function split_preserving_lines(content: string) -> string[] {
    if (!content) {
        return [];
    }
    let lines: string[] = [];
    let pos = 0;
    let n = content.length();
    while (pos < n) {
        let rel_nl = content.slice(pos, n).index_of("\n");
        if (rel_nl != null) {
            let end = pos + rel_nl + 1;
            lines.push(content.slice(pos, end));
            pos = end;
        } else {
            lines.push(content.slice(pos, n));
            pos = n;
        }
    }
    lines
}

function scrub_header_env(header: map<string, baml.json.json>) -> map<string, baml.json.json> {
    let raw_env = header.get("env") ?? null;
    if (raw_env is map<string, baml.json.json>) {
        let filtered: map<string, baml.json.json> = {};
        for (let key in SAFE_ENV_KEYS) {
            if (raw_env.has(key)) {
                filtered.set(key, raw_env[key]);
            }
        }
        let updated = { ...header };
        updated.set("env", filtered);
        updated
    } else {
        header
    }
}

function redact_stdout_text(
    text: string,
    osc_re: baml.regex.Regex,
    redact_map: map<string, string>,
    strip_osc: bool,
) -> (string, int, int) {
    let data = text;
    let osc_count = 0;
    let redact_count = 0;

    if (strip_osc) {
        osc_count = osc_re.match_all(data).length();
        if (osc_count > 0) {
            data = data.replace_all(osc_re, "");
        }
    }

    for (let entry in redact_map.entries().collect()) {
        let (let target, let replacement) = entry;
        if (target && data.includes(target)) {
            redact_count += count_substring(data, target);
            data = data.replace_all(target, replacement);
        }
    }

    (data, osc_count, redact_count)
}

function sanitize_cast_text(
    content: string,
    redact_map: map<string, string>,
    options: SanitizeOptions,
) -> SanitizeResult throws CastError | baml.json.SerializationError {
    let lines = split_preserving_lines(content);
    let first_line = lines.at(0)
        ?? throw CastError {
            message: "Error: Input file is empty.",
        };
    if (!first_line.trim()) {
        throw CastError {
            message: "Error: Input file is empty.",
        };
    }

    let parsed_header = baml.json.parse(first_line) catch (e) {
        baml.json.ParseError => throw CastError {
            message: `Error: Could not parse header JSON: ${e.message}`,
        },
    };
    let header_obj = match (parsed_header) {
        let m: map<string, baml.json.json> => m,
        _ => throw CastError {
            message: "Error: Header line must be a JSON object.",
        },
    };
    let final_header = if (options.scrub_env) {
        scrub_header_env(header_obj)
    } else {
        header_obj
    };

    let out_lines: string[] = [`${baml.json.stringify(final_header)}\n`];
    let osc_re = compile_regex(OSC_CONTEXT_PATTERN);
    let stripped_stdin_count = 0;
    let stripped_osc_count = 0;
    let redacted_occurrences = 0;

    for (let line in lines.slice(1, lines.length())) {
        let trimmed = line.trim();
        if (!trimmed) {
            continue;
        }
        if (trimmed.starts_with("#")) {
            let preserved = if (line.ends_with("\n")) {
                line
            } else {
                `${line}\n`
            };
            out_lines.push(preserved);
            continue;
        }

        let parsed_ev: baml.json.json = baml.json.parse(trimmed) catch (e) {
            baml.json.ParseError => continue,
        };
        let ev = match (parsed_ev) {
            let xs: baml.json.json[] => xs,
            _ => continue,
        };
        if (ev.length() < 3) {
            continue;
        }

        let event_type = ev[1];
        if (event_type == "x") {
            out_lines.push(`${baml.json.stringify(ev)}\n`);
            break;
        }
        if (options.strip_stdin && event_type == "i") {
            stripped_stdin_count += 1;
            continue;
        }

        let raw_data = ev[2];
        if (event_type == "o" && raw_data is string) {
            let (let cleaned, let osc_n, let red_n) =
                redact_stdout_text(raw_data, osc_re, redact_map, options.strip_osc);
            stripped_osc_count += osc_n;
            redacted_occurrences += red_n;
            ev[2] = cleaned;
        }
        out_lines.push(`${baml.json.stringify(ev)}\n`);
    }

    SanitizeResult {
        output_text: out_lines.join(""),
        stripped_stdin_count: stripped_stdin_count,
        stripped_osc_count: stripped_osc_count,
        redacted_occurrences: redacted_occurrences,
    }
}

function cli_usage() -> string {
    `
        Sanitize asciinema .cast files by stripping stdin events and redacting secrets.

        Usage:
          baml run --project-dir .agents/skills/asciinema/scripts/sanitize_cast -- [OPTIONS] <INPUT> <OUTPUT>

        Options:
          --redact [PATTERN...]   Pairs of target=replacement strings (or bare target -> [REDACTED])
          --redact-file PATH      Text file with patterns to redact (one per line)
          --keep-stdin            Do not strip stdin ('i') events
          --keep-env              Preserve all environment variables in the header
          --keep-osc              Do not strip Linux/systemd OSC 3008 and OSC 7 sequences
          -h, --help              Show this help message
    `
}

function split_option_arg(arg: string) -> (string, string?) {
    if (arg.starts_with("-") && arg != "--") {
        let eq = arg.index_of("=");
        if (eq != null) {
            return (arg.slice(0, eq), arg.slice(eq + 1, arg.length()));
        }
    }
    (arg, null)
}

function reject_unexpected_value(flag: string, inline_val: string?) -> void
    throws baml.errors.InvalidArgument
{
    if (inline_val != null) {
        throw baml.errors.InvalidArgument {
            message: `option ${flag} does not take a value`,
        };
    }
}

function resolve_value_flag(flag: string, inline_val: string?, next_val: string?) -> (string, int)
    throws baml.errors.InvalidArgument
{
    if (inline_val != null) {
        if (!inline_val) {
            throw baml.errors.InvalidArgument {
                message: `missing value for ${flag}`,
            };
        }
        return (inline_val, 0);
    }
    let val = next_val
        ?? throw baml.errors.InvalidArgument {
            message: `missing value for ${flag}`,
        };
    (val, 1)
}

function parse_cli_args(args: string[]) -> CliAction throws baml.errors.InvalidArgument {
    let positionals: string[] = [];
    let cli_patterns: string[] = [];
    let redact_file: string? = null;
    let strip_stdin = true;
    let scrub_env = true;
    let strip_osc = true;

    let i = 0;
    let positional_only = false;
    while (i < args.length()) {
        let arg = args.at(i) ?? "";
        if (positional_only) {
            positionals.push(arg);
            i += 1;
            continue;
        }
        if (arg == "--") {
            positional_only = true;
            i += 1;
            continue;
        }
        let (let flag, let inline_val) = split_option_arg(arg);
        match (flag) {
            "-h" | "--help" => {
                reject_unexpected_value(flag, inline_val);
                return ShowHelp {};
            },
            "--keep-stdin" => {
                reject_unexpected_value(flag, inline_val);
                strip_stdin = false;
            },
            "--keep-env" => {
                reject_unexpected_value(flag, inline_val);
                scrub_env = false;
            },
            "--keep-osc" => {
                reject_unexpected_value(flag, inline_val);
                strip_osc = false;
            },
            "--redact-file" => {
                let (let val, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                redact_file = val;
                i += extra;
            },
            "--redact" => {
                if (inline_val != null) {
                    cli_patterns.push(inline_val);
                } else {
                    while (i + 1 < args.length()) {
                        let next_arg = args.at(i + 1) ?? "";
                        if (next_arg.starts_with("-")) {
                            break;
                        }
                        cli_patterns.push(next_arg);
                        i += 1;
                    }
                }
            },
            _ => {
                if (arg.starts_with("-")) {
                    throw baml.errors.InvalidArgument {
                        message: `unknown option: ${arg}`,
                    };
                }
                positionals.push(arg);
            },
        }
        i += 1;
    }

    if (positionals.length() != 2) {
        throw baml.errors.InvalidArgument {
            message: `expected <input> and <output> arguments, got ${positionals.length()}`,
        };
    }

    RunSanitize {
        input_path: positionals[0],
        output_path: positionals[1],
        cli_patterns: cli_patterns,
        redact_file: redact_file,
        options: SanitizeOptions {
            strip_stdin: strip_stdin,
            scrub_env: scrub_env,
            strip_osc: strip_osc,
        },
    }
}

function sanitize_file(
    input_path: string,
    output_path: string,
    redact_map: map<string, string>,
    options: SanitizeOptions,
) -> SanitizeResult
    throws CastError | baml.errors.Io | baml.errors.ParseError | baml.json.SerializationError
{
    let content = baml.fs.read(input_path);
    let result = sanitize_cast_text(content, redact_map, options);
    let parent = baml.path.parent(output_path);
    if (parent != null && parent != "") {
        baml.fs.mkdir(parent, baml.fs.MkdirOptions { recursive: true });
    }
    baml.fs.write(output_path, result.output_text);
    result
}

function strip_program_args(argv: string[]) -> string[] {
    let exe = (argv.at(0) ?? "").to_lower_case();
    if ((exe.ends_with("baml-cli") || exe.ends_with("baml-cli.exe")) && argv.length() >= 2) {
        argv.slice(2, argv.length())
    } else if (argv.length() > 0) {
        argv.slice(1, argv.length())
    } else {
        []
    }
}

function main() -> void {
    let user_args = strip_program_args(baml.sys.argv());
    let action = parse_cli_args(user_args) catch (e) {
        baml.errors.InvalidArgument => {
            baml.io.eprintln(`error: ${e.message}`);
            baml.io.eprintln(cli_usage());
            baml.sys.exit(2)
        },
    };

    match (action) {
        ShowHelp => {
            baml.io.println(cli_usage());
        },
        let run: RunSanitize => {
            let rf = run.redact_file;
            let file_content: string? = if (rf != null) {
                baml.fs.read(rf) catch (e) {
                    baml.errors.Io => {
                        baml.io.eprintln(`Error: Failed to read redact file ${rf}: ${e.message}`);
                        baml.sys.exit(1)
                    },
                    baml.errors.ParseError => {
                        baml.io.eprintln(`Error: Failed to decode redact file ${rf}: ${e.message}`);
                        baml.sys.exit(1)
                    },
                }
            } else {
                null
            };
            let redact_map = parse_redact_entries(run.cli_patterns, file_content);
            let result = sanitize_file(
                run.input_path,
                run.output_path,
                redact_map,
                run.options,
            ) catch (e) {
                CastError => {
                    baml.io.eprintln(e.to_string());
                    baml.sys.exit(1)
                },
                baml.errors.Io => {
                    baml.io.eprintln(`Error: ${e.message}`);
                    baml.sys.exit(1)
                },
                baml.errors.ParseError => {
                    baml.io.eprintln(`Error: ${e.message}`);
                    baml.sys.exit(1)
                },
                baml.json.SerializationError => {
                    baml.io.eprintln(`Error: ${e.message}`);
                    baml.sys.exit(1)
                },
            };
            baml.io.println(`
                Sanitization complete: ${run.output_path}
                  - Stdin ('i') events stripped: ${result.stripped_stdin_count}
                  - OSC 3008/7 metadata sequences stripped: ${result.stripped_osc_count}
                  - Secret pattern replacements: ${result.redacted_occurrences}
            `);
        },
    }
}
