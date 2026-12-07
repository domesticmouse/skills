function default_opts() -> SanitizeOptions {
    SanitizeOptions {
        strip_stdin: true,
        scrub_env: true,
        strip_osc: true,
    }
}

testset "sanitize_cast_text core behavior" {
    test "scrubs env, strips stdin, redacts secrets, keeps comments, stops on exit" {
        let osc3008 = `\\u001b]3008;user=brett;cwd=/Users/brett\\u0007`;
        let osc7 = `\\u001b]7;file://host/tmp\\u001b\\\\`;

        let raw_cast = [
            `{"version":3,"term":{"cols":80,"rows":24},"env":{"TERM":"xterm-256color","SHELL":"/bin/zsh","SECRET_TOKEN":"ghp_12345"}}`,
            `# recording comment`,
            `[0.10,"i","my-password\\n"]`,
            `[0.20,"o","${osc3008}token=ghp_12345 token2=ghp_12345 ${osc7}host=internal.corp"]`,
            `not valid json`,
            `[0.30,"o"]`,
            `[0.50,"x","0"]`,
            `[1.00,"o","outer shell leakage after exit"]`,
        ]
        .join("\n")
            + "\n";

        let redact_map =
            parse_redact_entries(["ghp_12345=REDACTED", "internal.corp=example.com"], null);
        let res = sanitize_cast_text(raw_cast, redact_map, default_opts());

        assert.equal(res.stripped_stdin_count, 1);
        assert.equal(res.stripped_osc_count, 2);
        assert.equal(res.redacted_occurrences, 3);
        assert.contains(res.output_text, `"TERM":"xterm-256color"`);
        assert.contains(res.output_text, `"SHELL":"/bin/zsh"`);
        assert.is_true(!res.output_text.includes("SECRET_TOKEN"));
        assert.is_true(!res.output_text.includes("my-password"));
        assert.is_true(!res.output_text.includes("3008;"));
        assert.is_true(!res.output_text.includes("file://host/tmp"));
        assert.contains(res.output_text, "# recording comment\n");
        assert.contains(
            res.output_text,
            "token=REDACTED token2=REDACTED host=example.com",
        );
        assert.contains(res.output_text, `"x","0"`);
        assert.is_true(!res.output_text.includes("outer shell leakage"))
    }

    test "keep flags preserve stdin, env, and OSC sequences" {
        let raw_cast = [
            `{"version":2,"width":80,"height":24,"env":{"TERM":"xterm","API_KEY":"xyz"}}`,
            `[0.1,"i","ls\\n"]`,
            `[0.2,"o","\\u001b]7;file://host/dir\\u0007ok"]`,
        ]
        .join("\n");

        let opts = SanitizeOptions {
            strip_stdin: false,
            scrub_env: false,
            strip_osc: false,
        };
        let res = sanitize_cast_text(raw_cast, {}, opts);
        assert.equal(res.stripped_stdin_count, 0);
        assert.equal(res.stripped_osc_count, 0);
        assert.contains(res.output_text, `"API_KEY":"xyz"`);
        assert.contains(res.output_text, `"i","ls\\n"`);
        assert.contains(res.output_text, `file://host/dir`)
    }

    test "rejects empty input and invalid header JSON" {
        let empty_err = sanitize_cast_text("", {}, default_opts()) catch (e) {
            CastError => e.to_string(),
        };
        assert.is_true(empty_err is string && empty_err.includes("empty"));

        let bad_hdr = sanitize_cast_text("{not-json\n", {}, default_opts()) catch (e) {
            CastError => e.to_string(),
        };
        assert.is_true(bad_hdr is string && bad_hdr.includes("header JSON"))
    }
}

testset "redact file, CLI parsing, and file round-trip" {
    test "parse_redact_entries parses bare targets, key=val, comments, and blanks" {
        let entries = parse_redact_entries(
            ["bare_secret", "a=b=c"],
            "# comment\n\n  token_one  \n  host=example.org  \n",
        );
        assert.equal(entries.get("bare_secret"), "[REDACTED]");
        assert.equal(entries.get("a"), "b=c");
        assert.equal(entries.get("token_one"), "[REDACTED]");
        assert.equal(entries.get("host"), "example.org");
        assert.is_true(!entries.has("# comment"))
    }

    test "parse_cli_args handles positional, --redact, flags, help, and errors" {
        assert.is_true(parse_cli_args(["--help"]) is ShowHelp);
        let action = parse_cli_args([
            "in.cast",
            "out.cast",
            "--redact",
            "secret=MASKED",
            "bare",
            "--redact-file",
            "secrets.txt",
            "--keep-osc",
        ]);
        let run = match (action) {
            let r: RunSanitize => r,
            ShowHelp => throw baml.errors.InvalidArgument {
                message: "unexpected ShowHelp",
            },
        };
        assert.equal(run.input_path, "in.cast");
        assert.equal(run.output_path, "out.cast");
        assert.equal(run.cli_patterns, ["secret=MASKED", "bare"]);
        assert.equal(run.redact_file, "secrets.txt");
        assert.is_true(run.options.strip_stdin);
        assert.is_true(run.options.scrub_env);
        assert.is_true(!run.options.strip_osc);

        let missing = parse_cli_args(["only_one.cast"]) catch (e) {
            baml.errors.InvalidArgument => e.message,
        };
        assert.is_true(
            missing is string && missing.includes("expected <input> and <output>"),
        )
    }

    test "sanitize_file writes sanitized output to disk" {
        let dir = `/tmp/baml-sanitize-cast-test-${baml.sys.pid()}`;
        baml.fs.remove_dir_all(dir);
        baml.fs.mkdir(dir, baml.fs.MkdirOptions { recursive: true });
        defer {
            baml.fs.remove_dir_all(dir) catch (_) {
                baml.errors.Io => null,
            };
        }

        let in_path = `${dir}/in.cast`;
        let out_path = `${dir}/nested/out.cast`;
        baml.fs.write(
            in_path,
            `{"version":3,"env":{"TERM":"xterm","SECRET":"s"}}\n[0.1,"o","pw=hunter2"]\n`,
        );
        let res = sanitize_file(
            in_path,
            out_path,
            parse_redact_entries(["hunter2"], null),
            default_opts(),
        );
        assert.equal(res.redacted_occurrences, 1);
        let written = baml.fs.read(out_path);
        assert.contains(written, "[REDACTED]");
        assert.is_true(!written.includes("hunter2"));
        assert.is_true(!written.includes("SECRET"))
    }
}
