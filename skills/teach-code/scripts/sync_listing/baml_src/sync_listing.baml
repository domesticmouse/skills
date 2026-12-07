const COMMON_ENTRYPOINTS: string[] = [
    "src/main.rs",
    "src/lib.rs",
    "main.rs",
    "main.py",
    "app.py",
    "src/main.c",
    "main.c",
    "src/main.cpp",
    "main.cpp",
    "src/index.ts",
    "index.ts",
    "src/main.go",
    "main.go",
];

const TOKEN_TRIM_CHARS = "`(),:;\"'";

class SyncError {
    message: string,

    implements baml.ToString {
        function to_string(self) -> string {
            self.message
        }
    }
}

class LineSlice {
    text: string,
    start: int,
    next_start: int,
}

class ListingSpan {
    body_start: int,
    body_end: int,
    body: string,
}

class LessonPair {
    lesson: string,
    source: string,
}

class CliOptions {
    root: string?,
    lesson: string?,
    source: string?,
    write: bool,
}

class ShowHelp {}

type CliAction = ShowHelp | CliOptions;

function compile_regex(pattern: string) -> baml.regex.Regex {
    baml.regex.new(pattern) catch (e) {
        baml.regex.Error => baml.sys.panic(`invalid static regex '${pattern}': ${e.message}`),
    }
}

function is_dir(path: string) -> bool {
    let meta = baml.fs.metadata(path) catch (e) {
        baml.errors.Io => return false,
    };
    meta.is_dir
}

function is_file(path: string) -> bool {
    let meta = baml.fs.metadata(path) catch (e) {
        baml.errors.Io => return false,
    };
    meta.is_file
}

function normalize_abs(path: string) -> string throws baml.errors.Io {
    baml.fs.canonicalize(path) catch (e) {
        baml.errors.Io => baml.path.absolute(path),
    }
}

function path_basename(path: string) -> string {
    let trimmed = if (path.length() > 1 && path.ends_with("/")) {
        path.slice(0, path.length() - 1)
    } else {
        path
    };
    let idx = trimmed.last_index_of("/");
    if (idx != null) {
        trimmed.slice(idx + 1, trimmed.length())
    } else {
        trimmed
    }
}

function path_stem(path: string) -> string {
    let name = path_basename(path);
    let dot = name.last_index_of(".");
    if (dot != null && dot > 0) {
        name.slice(0, dot)
    } else {
        name
    }
}

function rel_path(path: string, root_dir: string) -> string {
    if (path == root_dir) {
        return ".";
    }
    let prefix = if (root_dir.ends_with("/")) {
        root_dir
    } else {
        `${root_dir}/`
    };
    if (path.starts_with(prefix)) {
        path.slice(prefix.length(), path.length())
    } else {
        path
    }
}

function split_lines_with_offsets(text: string) -> LineSlice[] {
    let out: LineSlice[] = [];
    let pos = 0;
    let total = text.length();
    while (pos < total) {
        let rest = text.slice(pos, total);
        let rel_nl = rest.index_of("\n");
        let line_end = if (rel_nl != null) {
            pos + rel_nl
        } else {
            total
        };
        let next_start = if (rel_nl != null) {
            line_end + 1
        } else {
            total
        };
        let content_end = if (line_end > pos && text.at(line_end - 1) == "\r") {
            line_end - 1
        } else {
            line_end
        };
        out.push(LineSlice {
            text: text.slice(pos, content_end),
            start: pos,
            next_start: next_start,
        });
        pos = next_start;
    }
    out
}

function match_listing_heading(line: string) -> string? {
    // Matches `## Complete ... Listing` or `### Step N: Complete ... Listing {#id}`.
    let re = compile_regex(
        "^#{2,3}\\s+(?:Step\\s+\\d+:\\s+)?Complete\\b([^\\n]*)\\bListing(?:\\s+\\{#[-A-Za-z0-9_:]+\\})?\\s*$",
    );
    let m = re.match_full(line) ?? return null;
    m.groups.at(1)?.text ?? ""
}

function is_markdown_heading(line: string) -> bool {
    // Matches top-level H1..H3 Markdown headings.
    compile_regex("^#{1,3}\\s").has_match(line)
}

function is_closing_fence(line: string) -> bool {
    // Matches a closing triple-backtick code fence line.
    compile_regex("^\\x60\\x60\\x60\\s*$").has_match(line)
}

function find_complete_listing_span(lesson_text: string) -> ListingSpan? {
    let lines = split_lines_with_offsets(lesson_text);
    let in_candidate = false;
    let in_body = false;
    let body_start = 0;

    for (let line in lines) {
        if (in_body) {
            if (is_closing_fence(line.text)) {
                return ListingSpan {
                    body_start: body_start,
                    body_end: line.start,
                    body: lesson_text.slice(body_start, line.start),
                };
            }
            continue;
        }
        if (in_candidate) {
            if (line.text.starts_with("```")) {
                in_body = true;
                in_candidate = false;
                body_start = line.next_start;
                continue;
            }
            if (is_markdown_heading(line.text)) {
                in_candidate = match_listing_heading(line.text) != null;
                continue;
            }
        } else if (match_listing_heading(line.text) != null) {
            in_candidate = true;
        }
    }
    null
}

function strip_token_punctuation(token: string) -> string {
    let start = 0;
    let end = token.length();
    while (start < end) {
        let ch = token.at(start) ?? "";
        if (TOKEN_TRIM_CHARS.includes(ch)) {
            start += 1;
        } else {
            break;
        }
    }
    while (end > start) {
        let ch = token.at(end - 1) ?? "";
        if (TOKEN_TRIM_CHARS.includes(ch)) {
            end -= 1;
        } else {
            break;
        }
    }
    token.slice(start, end)
}

function resolve_root_dir(explicit_root: string?, lesson_path: string?) -> string
    throws baml.errors.Io
{
    if (explicit_root != null) {
        return normalize_abs(explicit_root);
    }
    let cwd = normalize_abs(baml.sys.current_dir());
    if (is_dir(baml.path.join([cwd, "lessons"]))) {
        return cwd;
    }
    let tutorial_dir = baml.path.join([cwd, "tutorial"]);
    if (is_dir(baml.path.join([tutorial_dir, "lessons"]))) {
        return normalize_abs(tutorial_dir);
    }
    if (lesson_path != null) {
        let resolved_lesson = normalize_abs(lesson_path);
        let lessons_parent = baml.path.parent(resolved_lesson);
        if (lessons_parent != null && path_basename(lessons_parent) == "lessons") {
            let course_root = baml.path.parent(lessons_parent);
            if (course_root != null && is_dir(baml.path.join([course_root, "apps"]))) {
                return course_root;
            }
        }
    }
    cwd
}

function has_parent_segment(rel_candidate: string) -> bool {
    rel_candidate.split("/").some((part) -> { part == ".." })
}

function find_heading_candidate(heading_body: string, app_dir: string) -> string? {
    // Split on whitespace to inspect path tokens mentioned inside the Complete Listing heading.
    let tokens = compile_regex("\\s+").split(heading_body.trim());
    for (let raw_token in tokens) {
        let token = strip_token_punctuation(raw_token);
        if (!token || token == "." || token == "..") {
            continue;
        }
        if (baml.path.is_absolute(token) || has_parent_segment(token)) {
            continue;
        }
        let direct = baml.path.join([app_dir, token]);
        if (is_file(direct)) {
            return direct;
        }
        let under_src = baml.path.join([app_dir, "src", token]);
        if (is_file(under_src)) {
            return under_src;
        }
    }
    null
}

function default_source_for_lesson(
    lesson_path: string,
    apps_dir: string,
    lesson_text: string? = null,
) -> string throws SyncError | baml.errors.Io | baml.errors.ParseError {
    let stem = path_stem(lesson_path);
    let app_dir = baml.path.join([apps_dir, stem]);
    let text = lesson_text ?? baml.fs.read(lesson_path);

    for (let line in split_lines_with_offsets(text)) {
        let heading_body = match_listing_heading(line.text);
        if (heading_body != null) {
            let found = find_heading_candidate(heading_body, app_dir);
            if (found != null) {
                return found;
            }
            break;
        }
    }

    for (let entrypoint in COMMON_ENTRYPOINTS) {
        let candidate = baml.path.join([app_dir, entrypoint]);
        if (is_file(candidate)) {
            return candidate;
        }
    }

    throw SyncError {
        message: `Could not infer companion source file for ${lesson_path}`,
    };
}

function normalize_source_text(raw: string) -> string {
    let end = raw.length();
    while (end > 0 && raw.at(end - 1) == "\n") {
        end -= 1;
    }
    `${raw.slice(0, end)}\n`
}

function count_lines(text: string) -> int {
    let n = text.length();
    if (n == 0) {
        return 0;
    }
    let trimmed = if (text.ends_with("\n")) {
        text.slice(0, n - 1)
    } else {
        text
    };
    if (!trimmed && n > 0) {
        1
    } else {
        trimmed.split("\n").length()
    }
}

function process_pair(
    lesson_path: string,
    source_path: string,
    root_dir: string,
    write: bool,
) -> bool throws baml.errors.Io | baml.errors.ParseError {
    let lesson_text = baml.fs.read(lesson_path);
    let source_text = normalize_source_text(baml.fs.read(source_path));

    let span = find_complete_listing_span(lesson_text);
    if (span == null) {
        baml.io.eprintln(
            `[ERROR] ${rel_path(lesson_path, root_dir)}: no Complete Listing fenced block found`,
        );
        return false;
    }

    let line_count = count_lines(source_text);
    if (span.body == source_text) {
        baml.io.println(
            `[OK] ${path_basename(lesson_path)} == ${rel_path(source_path, root_dir)} (${line_count} lines)`,
        );
        return true;
    }

    if (write) {
        let updated = `${lesson_text.slice(0, span.body_start)}${source_text}${lesson_text.slice(
            span.body_end,
            lesson_text.length(),
        )}`;
        baml.fs.write(lesson_path, updated);
        baml.io.println(
            `[UPDATED] ${path_basename(lesson_path)} <- ${rel_path(source_path, root_dir)} (${line_count} lines)`,
        );
        return true;
    }

    baml.io.eprintln(
        `[MISMATCH] ${rel_path(lesson_path, root_dir)} differs from ${rel_path(source_path, root_dir)}`,
    );
    false
}

function discover_lessons(lessons_dir: string) -> string[] throws baml.errors.Io {
    if (!is_dir(lessons_dir)) {
        return [];
    }
    // Matches numbered lesson Markdown filenames like "0001-intro.md".
    let re = compile_regex("^\\d{4}-.*\\.md$");
    let entries = baml.fs.read_dir(lessons_dir);
    let paths = entries
        .filter((e) -> { !e.is_dir && re.match_full(e.name) != null })
        .map((e) -> { baml.path.join([lessons_dir, e.name]) });
    paths.sort_by_key((p) -> { p })
}

function cli_usage() -> string {
    `
        Check or update Complete Listing code blocks in lessons/*.md from companion files in apps/.

        Usage:
          baml run --project-dir .agents/skills/teach-code/scripts/sync_listing -- [OPTIONS]

        Options:
          --root PATH     Course workspace root (defaults to cwd or ./tutorial)
          --lesson PATH   Single lesson Markdown file
          --source PATH   Companion source file for --lesson
          --write         Rewrite mismatched Complete Listing blocks from companion source files
          --check         Verify Complete Listing blocks match companion source files (default)
          -h, --help      Show this help message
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

function reject_unexpected_value(flag: string, inline_val: string?) -> void
    throws baml.errors.InvalidArgument
{
    if (inline_val != null) {
        throw baml.errors.InvalidArgument {
            message: `option ${flag} does not take a value`,
        };
    }
}

function parse_cli_args(args: string[]) -> CliAction throws baml.errors.InvalidArgument {
    let root_dir: string? = null;
    let lesson: string? = null;
    let source: string? = null;
    let write = false;

    let i = 0;
    while (i < args.length()) {
        let arg = args.at(i) ?? "";
        let (let flag, let inline_val) = split_option_arg(arg);
        match (flag) {
            "-h" | "--help" => {
                reject_unexpected_value(flag, inline_val);
                return ShowHelp {};
            },
            "--root" => {
                let (let val, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                root_dir = val;
                i += extra;
            },
            "--lesson" => {
                let (let val, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                lesson = val;
                i += extra;
            },
            "--source" => {
                let (let val, let extra) = resolve_value_flag(flag, inline_val, args.at(i + 1));
                source = val;
                i += extra;
            },
            "--write" => {
                reject_unexpected_value(flag, inline_val);
                write = true;
            },
            "--check" => {
                reject_unexpected_value(flag, inline_val);
                write = false;
            },
            _ => {
                throw baml.errors.InvalidArgument {
                    message: `unexpected argument: ${arg}`,
                };
            },
        }
        i += 1;
    }

    if (source != null && lesson == null) {
        throw baml.errors.InvalidArgument {
            message: "--source requires --lesson",
        };
    }

    CliOptions {
        root: root_dir,
        lesson: lesson,
        source: source,
        write: write,
    }
}

function run_sync(opts: CliOptions) -> bool
    throws SyncError | baml.errors.Io | baml.errors.ParseError
{
    let root_dir = resolve_root_dir(opts.root, opts.lesson);
    let lessons_dir = baml.path.join([root_dir, "lessons"]);
    let apps_dir = baml.path.join([root_dir, "apps"]);

    let pairs: LessonPair[] = [];
    let explicit_lesson = opts.lesson;
    if (explicit_lesson != null) {
        let lesson = normalize_abs(explicit_lesson);
        let lesson_text = baml.fs.read(lesson);
        let explicit_source = opts.source;
        let source = if (explicit_source != null) {
            normalize_abs(explicit_source)
        } else {
            default_source_for_lesson(lesson, apps_dir, lesson_text = lesson_text)
        };
        pairs.push(LessonPair {
            lesson: lesson,
            source: source,
        });
    } else {
        for (let lesson in discover_lessons(lessons_dir)) {
            let source = default_source_for_lesson(lesson, apps_dir);
            pairs.push(LessonPair {
                lesson: lesson,
                source: source,
            });
        }
    }

    if (pairs.length() == 0) {
        baml.io.eprintln(`No lesson files found in ${lessons_dir}.`);
        return false;
    }

    let all_ok = true;
    for (let pair in pairs) {
        if (!process_pair(pair.lesson, pair.source, root_dir, opts.write)) {
            all_ok = false;
        }
    }
    all_ok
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
        let opts: CliOptions => {
            let ok = run_sync(opts) catch (e) {
                SyncError => {
                    baml.io.eprintln(`error: ${e.to_string()}`);
                    baml.sys.exit(1)
                },
                baml.errors.Io => {
                    baml.io.eprintln(`error: ${e.message}`);
                    baml.sys.exit(1)
                },
                baml.errors.ParseError => {
                    baml.io.eprintln(`error: ${e.message}`);
                    baml.sys.exit(1)
                },
            };
            if (!ok) {
                baml.sys.exit(1);
            }
        },
    }
}
