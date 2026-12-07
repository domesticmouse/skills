const DEFAULT_HOLD_SECONDS = 3.0;
const DEFAULT_EXIT_PATTERNS: string[] = [
    "(?i)press ctrl\\+d again to exit",
    "(?i)Resume with -c \\(or command below\\):",
    "(?i)\\b(?:exit|logout)\\r?\\n",
];

class CastError {
    message: string,

    implements baml.ToString {
        function to_string(self) -> string {
            self.message
        }
    }
}

class CastEvent {
    parsed: baml.json.json[]?,
    raw_line: string,

    function is_event(self) -> bool {
        let p = self.parsed;
        p != null && p.length() >= 2
    }
}

class CastDocument {
    header: map<string, baml.json.json>,
    header_raw: string,
    events: CastEvent[],
}

class DurationStats {
    version: int,
    raw_duration: float,
    capped_duration: float,
    idle_limit: float?,
    event_counts: map<string, int>,
    total_events: int,
}

class TrimOptions {
    input_path: string,
    output_path: string?,
    in_place: bool,
    info: bool,
    hold: float,
    idle_limit: float?,
    cut_at: string?,
    cut_regex: string?,
    cut_index: int?,
    to_v2: bool,
}

class ShowHelp {}

type CliAction = ShowHelp | TrimOptions;

class TrimResult {
    document: CastDocument,
    orig_stats: DurationStats,
    new_stats: DurationStats,
    stripped_events: int,
}

function compile_static_regex(pattern: string) -> baml.regex.Regex {
    baml.regex.new(pattern) catch (e) {
        baml.regex.Error => baml.sys.panic(`invalid static regex '${pattern}': ${e.message}`),
    }
}

function json_int(v: baml.json.json) -> int? {
    match (v) {
        let n: int => n,
        _ => null,
    }
}

function json_float(v: baml.json.json) -> float? {
    match (v) {
        let f: float => f,
        let n: int => n * 1.0,
        _ => null,
    }
}

function round_to(val: float, decimals: int) -> float {
    let scale = 10.0.pow(decimals * 1.0);
    (val * scale).round() / scale
}

function format_fixed(
    val: float,
    decimals: int,
    min_width: int = 0,
    zero_pad: bool = false,
) -> string {
    if (!val.is_finite()) {
        return `${val}`;
    }
    let neg = val < 0.0;
    let abs_val = if (neg) { -val } else { val };
    let scale = 10.0.pow(decimals * 1.0);
    let scaled = (abs_val * scale).iround() catch (e) {
        baml.errors.InvalidArgument => return `${val}`,
    };
    let scale_int = scale.iround() catch (e) {
        baml.errors.InvalidArgument => return `${val}`,
    };
    let int_part = scaled / scale_int;
    let frac_part = scaled % scale_int;
    let sign = if (neg) { "-" } else { "" };
    let body = if (decimals > 0) {
        let frac_str = `${frac_part}`;
        let padded_frac = "0".repeat(decimals - frac_str.length()) + frac_str;
        `${int_part}.${padded_frac}`
    } else {
        `${int_part}`
    };
    let total_len = sign.length() + body.length();
    if (total_len >= min_width) {
        `${sign}${body}`
    } else {
        let pad_count = min_width - total_len;
        if (zero_pad) {
            `${sign}${"0".repeat(pad_count)}${body}`
        } else {
            `${" ".repeat(pad_count)}${sign}${body}`
        }
    }
}

function format_duration(seconds: float) -> string {
    let s = if (seconds < 0.0) { 0.0 } else { seconds };
    let mins = (s / 60.0).itrunc() catch (e) {
        baml.errors.InvalidArgument => 0,
    };
    let rem_secs = s - (mins * 60.0);
    if (mins > 0) {
        `${mins}m ${format_fixed(rem_secs, 1, min_width = 4, zero_pad = true)}s (${format_fixed(s, 2)}s)`
    } else {
        `${format_fixed(s, 2)}s`
    }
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

function parse_cast_text(content: string) -> CastDocument throws CastError {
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
            message: `Error: Invalid header JSON: ${e.message}`,
        },
    };
    let header = match (parsed_header) {
        let m: map<string, baml.json.json> => m,
        _ => throw CastError {
            message: "Error: Invalid header JSON: expected object",
        },
    };

    let events: CastEvent[] = [];
    for (let line in lines.slice(1, lines.length())) {
        let trimmed = line.trim();
        if (!trimmed) {
            continue;
        }
        if (trimmed.starts_with("#")) {
            events.push(CastEvent {
                parsed: null,
                raw_line: line,
            });
            continue;
        }
        let parsed_ev: baml.json.json = baml.json.parse(trimmed) catch (e) {
            baml.json.ParseError => null,
        };
        let ev_list: baml.json.json[]? = match (parsed_ev) {
            let xs: baml.json.json[] => xs,
            _ => null,
        };
        events.push(CastEvent {
            parsed: ev_list,
            raw_line: line,
        });
    }

    CastDocument {
        header: header,
        header_raw: first_line,
        events: events,
    }
}

function cap_delta(dt: float, idle_limit: float?) -> float {
    if (idle_limit != null && idle_limit > 0.0 && dt > idle_limit) {
        idle_limit
    } else {
        dt
    }
}

function calculate_durations(
    header: map<string, baml.json.json>,
    events: CastEvent[],
    idle_limit_override: float? = null,
) -> DurationStats {
    let version = json_int(header.get("version") ?? null) ?? 2;
    let idle_limit = idle_limit_override ?? json_float(header.get("idle_time_limit") ?? null);

    let event_counts: map<string, int> = { "o": 0, "i": 0, "m": 0, "r": 0, "x": 0, "other": 0 };
    let raw_duration = 0.0;
    let capped_duration = 0.0;
    let prev_time = 0.0;

    for (let ev in events) {
        let parsed = ev.parsed;
        if (parsed == null || parsed.length() < 2) {
            continue;
        }
        let ev_type_raw = match (parsed[1]) {
            let s: string => s,
            _ => "other",
        };
        let count_key = if (event_counts.has(ev_type_raw)) {
            ev_type_raw
        } else {
            "other"
        };
        event_counts.set(count_key, (event_counts.get(count_key) ?? 0) + 1);

        let t_val = json_float(parsed[0]) ?? 0.0;
        if (version == 3) {
            raw_duration += t_val;
            capped_duration += cap_delta(t_val, idle_limit);
        } else {
            let dt = if (t_val > prev_time) {
                t_val - prev_time
            } else {
                0.0
            };
            raw_duration = t_val;
            capped_duration += cap_delta(dt, idle_limit);
            prev_time = t_val;
        }
    }

    let total_events = event_counts
        .values()
        .collect()
        .reduce((a, b) -> { a + b }, 0);
    DurationStats {
        version: version,
        raw_duration: raw_duration,
        capped_duration: capped_duration,
        idle_limit: idle_limit,
        event_counts: event_counts,
        total_events: total_events,
    }
}

function event_stdout_text(ev: CastEvent) -> string? {
    let parsed = ev.parsed;
    if (parsed == null || parsed.length() < 3 || parsed[1] != "o") {
        return null;
    }
    match (parsed[2]) {
        let s: string => s,
        _ => null,
    }
}

function matches_cut_rule(
    data: string,
    cut_at: string?,
    custom_re: baml.regex.Regex?,
    default_res: baml.regex.Regex[],
) -> bool {
    if (cut_at != null) {
        return data.includes(cut_at);
    }
    if (custom_re != null) {
        return custom_re.has_match(data);
    }
    for (let def_re in default_res) {
        if (def_re.has_match(data)) {
            return true;
        }
    }
    false
}

function find_cut_index(
    events: CastEvent[],
    cut_at: string? = null,
    cut_regex: string? = null,
    cut_index: int? = null,
) -> int? throws CastError {
    if (cut_index != null) {
        if (cut_index >= 0 && cut_index < events.length()) {
            return cut_index;
        }
        let max_idx = if (events.length() > 0) {
            events.length() - 1
        } else {
            0
        };
        throw CastError {
            message: `Error: Specified --cut-index ${cut_index} is out of bounds (0..${max_idx})`,
        };
    }

    let custom_re: baml.regex.Regex? = if (cut_regex != null) {
        baml.regex.new(cut_regex) catch (e) {
            baml.regex.Error => throw CastError {
                message: `Error: Invalid --cut-regex '${cut_regex}': ${e.message}`,
            },
        }
    } else {
        null
    };

    let default_res: baml.regex.Regex[] = if (cut_at == null && cut_regex == null) {
        DEFAULT_EXIT_PATTERNS.map((p) -> { compile_static_regex(p) })
    } else {
        []
    };

    let idx = 0;
    for (let ev in events) {
        let data = event_stdout_text(ev);
        if (data != null && matches_cut_rule(data, cut_at, custom_re, default_res)) {
            return idx;
        }
        idx += 1;
    }

    null
}

function format_info_report(title: string, stats: DurationStats) -> string {
    let underline = "=".repeat(title.length());
    let ec = stats.event_counts;
    let o_cnt = ec.get("o") ?? 0;
    let i_cnt = ec.get("i") ?? 0;
    let m_cnt = ec.get("m") ?? 0;
    let x_cnt = ec.get("x") ?? 0;
    let idle = stats.idle_limit;
    let playback_line = if (idle != null && idle > 0.0) {
        `Playback Duration:    ${format_duration(stats.capped_duration)} (capped at ${format_fixed(idle, 1)}s idle limit)`
    } else {
        `Playback Duration:    ${format_duration(stats.capped_duration)} (no idle_time_limit)`
    };
    `\n${title}\n${underline}\nFormat Version:       asciicast v${stats.version}\nTotal Events:         ${stats.total_events} (stdout: ${o_cnt}, stdin: ${i_cnt}, markers: ${m_cnt}, exit: ${x_cnt})\nRaw Duration:         ${format_duration(stats.raw_duration)}\n${playback_line}`
}

function serialize_cast(header_line: string, events: CastEvent[]) -> string {
    let out: string[] = [
        if (header_line.ends_with("\n")) {
            header_line
        } else {
            `${header_line}\n`
        },
    ];
    for (let ev in events) {
        out.push(if (ev.raw_line.ends_with("\n")) {
            ev.raw_line
        } else {
            `${ev.raw_line}\n`
        });
    }
    out.join("")
}

function convert_events_to_v2(
    header: map<string, baml.json.json>,
    events: CastEvent[],
) -> CastDocument throws baml.json.SerializationError {
    let raw_term = header.get("term") ?? null;
    let term: map<string, baml.json.json> = match (raw_term) {
        let m: map<string, baml.json.json> => m,
        _ => ({}),
    };
    let width = json_int(term.get("cols") ?? null) ?? json_int(header.get("width") ?? null) ?? 80;
    let height = json_int(term.get("rows") ?? null) ?? json_int(header.get("height") ?? null) ?? 24;

    let v2_header: map<string, baml.json.json> = { "version": 2, "width": width, "height": height };
    for (let key in ["timestamp", "idle_time_limit", "command", "title", "env"]) {
        if (header.has(key)) {
            v2_header.set(key, header[key]);
        }
    }
    if (term.has("theme")) {
        v2_header.set("theme", term["theme"]);
    } else if (header.has("theme")) {
        v2_header.set("theme", header["theme"]);
    }

    let v2_events: CastEvent[] = [];
    let abs_time = 0.0;
    let version = json_int(header.get("version") ?? null) ?? 2;
    for (let ev in events) {
        let parsed = ev.parsed;
        if (parsed == null || parsed.length() < 2) {
            continue;
        }
        let t_val = json_float(parsed[0]) ?? 0.0;
        let code = parsed[1];
        let data: baml.json.json = if (parsed.length() > 2) { parsed[2] } else { "" };
        abs_time = if (version == 3) {
            abs_time + t_val
        } else {
            t_val
        };
        let ts = round_to(abs_time, 6);
        let new_parsed: baml.json.json[] = if (code == "x") {
            [ts, "o", ""]
        } else {
            [ts, code, data]
        };
        let raw_line = `${baml.json.stringify(new_parsed)}\n`;
        v2_events.push(CastEvent {
            parsed: new_parsed,
            raw_line: raw_line,
        });
    }

    v2_header.set("duration", round_to(abs_time, 3));
    let header_raw = `${baml.json.stringify(v2_header)}\n`;
    CastDocument {
        header: v2_header,
        header_raw: header_raw,
        events: v2_events,
    }
}

function append_hold_event(
    header: map<string, baml.json.json>,
    header_raw: string,
    kept_events: CastEvent[],
    version: int,
    hold: float,
) -> (map<string, baml.json.json>, string, CastEvent[]) throws baml.json.SerializationError {
    let out_events = [...kept_events];
    let out_header = { ...header };
    if (version == 3) {
        let exit_ev: baml.json.json[] = [round_to(hold, 3), "x", "0"];
        let exit_line = `${baml.json.stringify(exit_ev)}\n`;
        out_events.push(CastEvent {
            parsed: exit_ev,
            raw_line: exit_line,
        });
        return (out_header, header_raw, out_events);
    }

    let last_time = 0.0;
    let idx = out_events.length() - 1;
    while (idx >= 0) {
        let p = out_events[idx].parsed;
        if (p != null && p.length() >= 1) {
            last_time = json_float(p[0]) ?? 0.0;
            break;
        }
        idx -= 1;
    }
    let total_time = round_to(last_time + hold, 3);
    let exit_ev: baml.json.json[] = [total_time, "o", ""];
    let exit_line = `${baml.json.stringify(exit_ev)}\n`;
    out_events.push(CastEvent {
        parsed: exit_ev,
        raw_line: exit_line,
    });

    let out_header_raw = if (out_header.has("duration")) {
        out_header.set("duration", total_time);
        `${baml.json.stringify(out_header)}\n`
    } else {
        header_raw
    };
    (out_header, out_header_raw, out_events)
}

function apply_trim(doc: CastDocument, options: TrimOptions) -> TrimResult
    throws CastError | baml.json.SerializationError
{
    let orig_stats = calculate_durations(
        doc.header,
        doc.events,
        idle_limit_override = options.idle_limit,
    );
    let cut_idx = find_cut_index(
        doc.events,
        cut_at = options.cut_at,
        cut_regex = options.cut_regex,
        cut_index = options.cut_index,
    );
    if (cut_idx == null && !options.to_v2) {
        throw CastError {
            message: "No matching exit sequence found to trim. No changes made.",
        };
    }

    let kept_events = if (cut_idx != null) {
        doc.events.slice(0, cut_idx)
    } else {
        [...doc.events]
    };

    let (let header, let header_raw, let events_with_hold) = if (cut_idx != null) {
        append_hold_event(
            doc.header,
            doc.header_raw,
            kept_events,
            orig_stats.version,
            options.hold,
        )
    } else {
        (doc.header, doc.header_raw, kept_events)
    };

    let final_doc = if (options.to_v2 && orig_stats.version == 3) {
        convert_events_to_v2(header, events_with_hold)
    } else {
        CastDocument {
            header: header,
            header_raw: header_raw,
            events: events_with_hold,
        }
    };

    let new_stats = calculate_durations(
        final_doc.header,
        final_doc.events,
        idle_limit_override = options.idle_limit,
    );
    TrimResult {
        document: final_doc,
        orig_stats: orig_stats,
        new_stats: new_stats,
        stripped_events: orig_stats.total_events - new_stats.total_events,
    }
}

function cli_usage() -> string {
    `
        Inspect asciicast duration and strip trailing Ctrl+D / exit sequences.

        Usage:
          baml run --project-dir .agents/skills/asciinema/scripts/trim_cast -- [OPTIONS] <INPUT> [OUTPUT]

        Options:
          -i, --in-place        Modify the input file in place
          --info                Display duration and timing information without modifying file
          --hold SECONDS        Duration to hold final frame before exit (default: 3.0)
          --idle-limit SECONDS  Override idle_time_limit from cast header
          --cut-at STR          Explicit substring in stdout ('o') data to trigger cutting
          --cut-regex PATTERN   Regex pattern in stdout ('o') data to trigger cutting
          --cut-index N         Explicit 0-based event index to cut at
          --to-v2               Convert asciicast v3 header and relative dt events to v2
          -h, --help            Show this help message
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
        return (inline_val, 0);
    }
    let val = next_val
        ?? throw baml.errors.InvalidArgument {
            message: `missing value for ${flag}`,
        };
    (val, 1)
}

function parse_float_flag(flag: string, raw: string) -> float throws baml.errors.InvalidArgument {
    let val = float.parse(raw) catch (e) {
        baml.errors.ParseError => throw baml.errors.InvalidArgument {
            message: `invalid float for ${flag}: ${raw}`,
        },
    };
    if (!val.is_finite() || val < 0.0) {
        throw baml.errors.InvalidArgument {
            message: `${flag} must be a non-negative finite number, got ${raw}`,
        };
    }
    val
}

function parse_int_flag(flag: string, raw: string) -> int throws baml.errors.InvalidArgument {
    int.parse(raw) catch (e) {
        baml.errors.ParseError => throw baml.errors.InvalidArgument {
            message: `invalid integer for ${flag}: ${raw}`,
        },
    }
}

function parse_cli_args(args: string[]) -> CliAction throws baml.errors.InvalidArgument {
    let positionals: string[] = [];
    let in_place = false;
    let info = false;
    let hold = DEFAULT_HOLD_SECONDS;
    let idle_limit: float? = null;
    let cut_at: string? = null;
    let cut_regex: string? = null;
    let cut_index: int? = null;
    let to_v2 = false;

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
            "-i" | "--in-place" => {
                reject_unexpected_value(flag, inline_val);
                in_place = true;
            },
            "--info" => {
                reject_unexpected_value(flag, inline_val);
                info = true;
            },
            "--to-v2" => {
                reject_unexpected_value(flag, inline_val);
                to_v2 = true;
            },
            "--hold" => {
                let (let raw, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                hold = parse_float_flag("--hold", raw);
                i += extra;
            },
            "--idle-limit" => {
                let (let raw, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                idle_limit = parse_float_flag("--idle-limit", raw);
                i += extra;
            },
            "--cut-at" => {
                let (let raw, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                cut_at = raw;
                i += extra;
            },
            "--cut-regex" => {
                let (let raw, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                cut_regex = raw;
                i += extra;
            },
            "--cut-index" => {
                let (let raw, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                cut_index = parse_int_flag("--cut-index", raw);
                i += extra;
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

    if (positionals.length() < 1 || positionals.length() > 2) {
        throw baml.errors.InvalidArgument {
            message: `expected <input> [output], got ${positionals.length()} positional argument(s)`,
        };
    }

    TrimOptions {
        input_path: positionals[0],
        output_path: positionals.at(1),
        in_place: in_place,
        info: info,
        hold: hold,
        idle_limit: idle_limit,
        cut_at: cut_at,
        cut_regex: cut_regex,
        cut_index: cut_index,
        to_v2: to_v2,
    }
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

function print_info_and_exit_detection(doc: CastDocument, opts: TrimOptions) -> void
    throws CastError
{
    let orig_stats = calculate_durations(
        doc.header,
        doc.events,
        idle_limit_override = opts.idle_limit,
    );
    baml.io.println(
        format_info_report(`Asciicast Timing Analysis: ${opts.input_path}`, orig_stats),
    );

    let auto_cut = find_cut_index(
        doc.events,
        cut_at = opts.cut_at,
        cut_regex = opts.cut_regex,
        cut_index = opts.cut_index,
    );
    if (auto_cut != null) {
        let ev = doc.events[auto_cut];
        let parsed = ev.parsed;
        let sample = if (parsed != null && parsed.length() > 2) {
            let text = match (parsed[2]) {
                let s: string => s,
                let other => `${other ?? "null"}`,
            };
            text.slice(0, if (text.length() < 60) {
                text.length()
            } else {
                60
            })
        } else {
            ""
        };
        let trimmed_stats = calculate_durations(
            doc.header,
            doc.events.slice(0, auto_cut),
            idle_limit_override = opts.idle_limit,
        );
        let saved_raw = orig_stats.raw_duration - trimmed_stats.raw_duration;
        let hold_dur = format_duration(trimmed_stats.raw_duration + opts.hold);
        baml.io.println(`
            Detected Trailing Exit Sequence at event #${auto_cut}:
              Payload sample: ${sample}
              Duration if trimmed (+${format_fixed(opts.hold, 1)}s hold): ${hold_dur}
              Time savable: ~${format_fixed(saved_raw, 2)}s

            To strip this sequence, run with --in-place or provide an output path:
              baml run --project-dir .agents/skills/asciinema/scripts/trim_cast -- ${opts.input_path} --in-place
        `);
    } else {
        baml.io.println(
            "\nNo trailing exit sequence pattern detected automatically.",
        );
    }
}

function run_trim(opts: TrimOptions) -> void
    throws CastError | baml.errors.Io | baml.errors.ParseError | baml.json.SerializationError
{
    let content = baml.fs.read(opts.input_path);
    let doc = parse_cast_text(content);

    if (opts.info || (opts.output_path == null && !opts.in_place)) {
        print_info_and_exit_detection(doc, opts);
        return;
    }

    let result = apply_trim(doc, opts);
    let out_path = if (opts.in_place) {
        opts.input_path
    } else {
        opts.output_path ?? opts.input_path
    };
    let rendered = serialize_cast(result.document.header_raw, result.document.events);
    let parent = baml.path.parent(out_path);
    if (parent != null && parent != "") {
        baml.fs.mkdir(parent, baml.fs.MkdirOptions { recursive: true });
    }
    baml.fs.write(out_path, rendered);

    baml.io.println(
        format_info_report(`Original: ${opts.input_path}`, result.orig_stats),
    );
    baml.io.println(format_info_report(`Trimmed: ${out_path}`, result.new_stats));
    let saved_raw = result.orig_stats.raw_duration - result.new_stats.raw_duration;
    let saved_capped = result.orig_stats.capped_duration - result.new_stats.capped_duration;
    baml.io.println(`
        Summary:
          Stripped events:       ${result.stripped_events} trailing events
          Held final frame:      ${format_fixed(opts.hold, 1)}s
          Net raw time saved:    ${format_fixed(saved_raw, 2)}s
    `);
    let idle = result.orig_stats.idle_limit;
    if (idle != null && idle > 0.0) {
        baml.io.println(
            `  Net playback time saved: ${format_fixed(saved_capped, 2)}s`,
        );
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
        let opts: TrimOptions => {
            run_trim(opts) catch (e) {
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
        },
    }
}
