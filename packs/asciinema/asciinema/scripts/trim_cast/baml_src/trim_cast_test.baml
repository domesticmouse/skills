function default_trim_opts() -> TrimOptions {
    TrimOptions {
        input_path: "in.cast",
        output_path: "out.cast",
        in_place: false,
        info: false,
        hold: 3.0,
        idle_limit: null,
        cut_at: null,
        cut_regex: null,
        cut_index: null,
        to_v2: false,
    }
}

testset "formatting and duration math" {
    test "format_fixed and format_duration match Python formatting" {
        assert.equal(format_fixed(3.5, 2), "3.50");
        assert.equal(format_fixed(5.0, 1, min_width = 4, zero_pad = true), "05.0");
        assert.equal(format_duration(0.0), "0.00s");
        assert.equal(format_duration(12.345), "12.35s");
        assert.equal(format_duration(65.0), "1m 05.0s (65.00s)")
    }

    test "calculates v3 and v2 durations with and without idle_time_limit" {
        let v3_cast = [
            `{"version":3,"term":{"cols":100,"rows":30},"idle_time_limit":2.0}`,
            `[0.5,"o","hello"]`,
            `[5.0,"o","world"]`,
            `[1.0,"i","x"]`,
        ]
        .join("\n");
        let v3_doc = parse_cast_text(v3_cast);
        let v3_stats = calculate_durations(v3_doc.header, v3_doc.events);
        assert.equal(v3_stats.version, 3);
        assert.approx_equal(v3_stats.raw_duration, 6.5, 0.0001);
        assert.approx_equal(v3_stats.capped_duration, 3.5, 0.0001);
        assert.equal(v3_stats.total_events, 3);
        assert.equal(v3_stats.event_counts.get("o"), 2);
        assert.equal(v3_stats.event_counts.get("i"), 1);

        let v2_cast = [
            `{"version":2,"width":80,"height":24,"idle_time_limit":1.5}`,
            `[0.5,"o","a"]`,
            `[4.5,"o","b"]`,
            `[5.0,"m","mark"]`,
        ]
        .join("\n");
        let v2_doc = parse_cast_text(v2_cast);
        let v2_stats = calculate_durations(v2_doc.header, v2_doc.events);
        assert.equal(v2_stats.version, 2);
        assert.approx_equal(v2_stats.raw_duration, 5.0, 0.0001);
        assert.approx_equal(v2_stats.capped_duration, 2.5, 0.0001);
        assert.equal(v2_stats.event_counts.get("m"), 1)
    }
}

testset "cut detection, trimming, and v2 conversion" {
    test "detects trailing exit sequence, trims v3, preserves untouched raw lines" {
        let raw_hdr = `{"version": 3, "term": {"cols": 120, "rows": 36}, "idle_time_limit": 2.0}\n`;
        let line0 = `[0.100, "o", "ls\\r\\n"]\n`;
        let line1 = `# kept comment\n`;
        let line2 = `[0.250,"o","press ctrl+d again to exit"]\n`;
        let line3 = `[1.500,"o","bye"]\n`;
        let doc = parse_cast_text(`${raw_hdr}${line0}${line1}${line2}${line3}`);

        let res = apply_trim(doc, default_trim_opts());
        assert.equal(res.document.header_raw, raw_hdr);
        assert.equal(res.document.events.length(), 3);
        assert.equal(res.document.events[0].raw_line, line0);
        assert.equal(res.document.events[1].raw_line, line1);
        assert.equal(res.document.events[2].parsed, [3.0, "x", "0"]);
        assert.equal(res.stripped_events, 1)
    }

    test "trims v2 and updates header duration when present" {
        let v2_cast = [
            `{"version":2,"width":80,"height":24,"duration":10.5}`,
            `[1.0,"o","start"]`,
            `[3.0,"o","exit\\n"]`,
            `[10.5,"o","shell"]`,
        ]
        .join("\n")
            + "\n";
        let doc = parse_cast_text(v2_cast);
        let opts = TrimOptions {
            ...default_trim_opts(),
            hold: 2.0,
        };
        let res = apply_trim(doc, opts);
        assert.equal(res.document.events.length(), 2);
        assert.equal(res.document.events[1].parsed, [3.0, "o", ""]);
        assert.contains(res.document.header_raw, `"duration":3`);
        assert.approx_equal(res.new_stats.raw_duration, 3.0, 0.0001)
    }

    test "supports --cut-at, --cut-regex, --cut-index, and --to-v2 conversion" {
        let v3_cast = [
            `{"version":3,"term":{"cols":90,"rows":28,"theme":{"fg":"#fff"}},"title":"Demo"}`,
            `[0.5,"o","step 1"]`,
            `[1.25,"o","DIAGNOSTIC: debug dump"]`,
            `[0.25,"x","0"]`,
        ]
        .join("\n")
            + "\n";
        let doc = parse_cast_text(v3_cast);

        assert.equal(find_cut_index(doc.events, cut_at = "DIAGNOSTIC"), 1);
        assert.equal(find_cut_index(doc.events, cut_regex = "^DIAG.*dump$"), 1);
        assert.equal(find_cut_index(doc.events, cut_index = 2), 2);

        let oob_err = find_cut_index(doc.events, cut_index = 99) catch (e) {
            CastError => e.to_string(),
        };
        assert.is_true(oob_err is string && oob_err.includes("out of bounds"));

        let opts = TrimOptions {
            ...default_trim_opts(),
            cut_at: "DIAGNOSTIC",
            hold: 1.5,
            to_v2: true,
        };
        let res = apply_trim(doc, opts);
        assert.equal(res.new_stats.version, 2);
        assert.contains(res.document.header_raw, `"width":90`);
        assert.contains(res.document.header_raw, `"height":28`);
        assert.contains(res.document.header_raw, `"title":"Demo"`);
        assert.contains(res.document.header_raw, `"duration":2`);
        assert.equal(res.document.events[0].parsed, [0.5, "o", "step 1"]);
        // Hold exit event in v3 -> [ts, "o", ""] in v2
        assert.equal(res.document.events[1].parsed, [2.0, "o", ""])
    }
}

testset "CLI parsing and file round-trip" {
    test "parse_cli_args handles options, flags, help, and errors" {
        assert.is_true(parse_cli_args(["-h"]) is ShowHelp);
        let action = parse_cli_args([
            "raw.cast",
            "trimmed.cast",
            "--hold=2.5",
            "--idle-limit",
            "1.5",
            "--cut-at",
            "press ctrl+d",
            "--to-v2",
        ]);
        let opts = match (action) {
            let o: TrimOptions => o,
            ShowHelp => throw baml.errors.InvalidArgument {
                message: "unexpected ShowHelp",
            },
        };
        assert.equal(opts.input_path, "raw.cast");
        assert.equal(opts.output_path, "trimmed.cast");
        assert.approx_equal(opts.hold, 2.5, 0.0001);
        assert.equal(opts.idle_limit, 1.5);
        assert.equal(opts.cut_at, "press ctrl+d");
        assert.is_true(opts.to_v2);

        let bad_hold = parse_cli_args(["raw.cast", "--hold", "-1"]) catch (e) {
            baml.errors.InvalidArgument => e.message,
        };
        assert.is_true(bad_hold is string && bad_hold.includes("non-negative"))
    }

    test "run_trim writes trimmed file in place" {
        let dir = `/tmp/baml-trim-cast-test-${baml.sys.pid()}`;
        baml.fs.remove_dir_all(dir);
        baml.fs.mkdir(dir, baml.fs.MkdirOptions { recursive: true });
        defer {
            baml.fs.remove_dir_all(dir) catch (_) {
                baml.errors.Io => null,
            };
        }

        let cast_path = `${dir}/demo.cast`;
        baml.fs.write(
            cast_path,
            `{"version":3,"term":{"cols":80,"rows":24}}\n[0.4,"o","hi"]\n[0.6,"o","logout\\n"]\n`,
        );
        run_trim(TrimOptions {
            ...default_trim_opts(),
            input_path: cast_path,
            output_path: null,
            in_place: true,
            hold: 2.0,
        });
        let updated = baml.fs.read(cast_path);
        assert.contains(updated, `"hi"`);
        assert.contains(updated, `[2.0,"x","0"]`);
        assert.is_true(!updated.includes("logout"))
    }
}
