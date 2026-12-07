function make_temp_course_dir(tag: string) -> string {
    let dir = `/tmp/baml-sync-listing-test-${tag}-${baml.sys.pid()}`;
    baml.fs.remove_dir_all(dir);
    baml.fs.mkdir(dir, baml.fs.MkdirOptions { recursive: true });
    dir
}

testset "heading and span parsing" {
    test "matches Complete Listing headings and ignores non-listing headings" {
        assert.equal(
            match_listing_heading("## Complete `app.py` Listing"),
            " `app.py` ",
        );
        assert.equal(
            match_listing_heading("### Step 2: Complete main.rs Listing {#full-listing}"),
            " main.rs ",
        );
        assert.equal(match_listing_heading("## Overview"), null);
        assert.equal(match_listing_heading("# Complete Listing"), null)
    }

    test "finds complete listing span across prose and skips intervening heading" {
        let doc = `
            # Lesson 1

            ## Complete main.py Listing

            Interrupted by another heading:

            ## Another Section

            ### Step 1: Complete app.py Listing {#app-listing}
            Some caption before code.

            \`\`\`python
            print("old")
            \`\`\`

            Done.
        `;
        let span = find_complete_listing_span(doc);
        assert.not_null(span);
        if (span != null) {
            assert.equal(span.body, "print(\"old\")\n");
            let updated = `${doc.slice(0, span.body_start)}print("new")\n${doc.slice(
                span.body_end,
                doc.length(),
            )}`;
            assert.contains(updated, "print(\"new\")");
            assert.is_true(!updated.includes("print(\"old\")"));
        }
    }
}

testset "path helpers and CLI parsing" {
    test "path helpers and strip_token_punctuation" {
        assert.equal(strip_token_punctuation("`src/lib.rs`,"), "src/lib.rs");
        assert.equal(
            rel_path("/course/apps/0001-intro/main.py", "/course"),
            "apps/0001-intro/main.py",
        );
        assert.equal(path_stem("/course/lessons/0001-intro.md"), "0001-intro");
        assert.equal(has_parent_segment("../secret.py"), true);
        assert.equal(has_parent_segment("src/main.py"), false)
    }

    test "parse_cli_args handles flags, =value, help, and validation" {
        assert.is_true(parse_cli_args(["--help"]) is ShowHelp);
        let action = parse_cli_args([
            "--root=/tmp/course",
            "--lesson",
            "lessons/0001-hello.md",
            "--source=apps/0001-hello/main.py",
            "--write",
        ]);
        let opts = match (action) {
            let o: CliOptions => o,
            ShowHelp => throw baml.errors.InvalidArgument {
                message: "unexpected ShowHelp",
            },
        };
        assert.equal(opts.root, "/tmp/course");
        assert.equal(opts.lesson, "lessons/0001-hello.md");
        assert.equal(opts.source, "apps/0001-hello/main.py");
        assert.is_true(opts.write);

        let err_msg = parse_cli_args(["--source", "main.py"]) catch (e) {
            baml.errors.InvalidArgument => e.message,
        };
        assert.is_true(
            err_msg is string && err_msg.includes("--source requires --lesson"),
        )
    }
}

testset "filesystem sync integration" {
    test "checks mismatch, writes update, and verifies parity with heading token and fallback" {
        let course_dir = make_temp_course_dir("integration");
        defer {
            baml.fs.remove_dir_all(course_dir) catch (_) {
                baml.errors.Io => null,
            };
        }

        baml.fs.mkdir(`${course_dir}/lessons`, baml.fs.MkdirOptions {
            recursive: true,
        });
        baml.fs.mkdir(`${course_dir}/apps/0001-alpha/src`, baml.fs.MkdirOptions {
            recursive: true,
        });
        baml.fs.mkdir(`${course_dir}/apps/0002-beta`, baml.fs.MkdirOptions {
            recursive: true,
        });

        // Lesson 1: explicitly names `custom.py` under src/ in heading
        baml.fs.write(
            `${course_dir}/apps/0001-alpha/src/custom.py`,
            "def greet():\n    return 'hi'\n",
        );
        baml.fs.write(`${course_dir}/lessons/0001-alpha.md`, `
            # Alpha

            ### Complete \`custom.py\` Listing

            \`\`\`python
            # stale
            \`\`\`
        `);

        // Lesson 2: falls back to COMMON_ENTRYPOINTS (main.py), also tests rejecting ../ escape
        baml.fs.write(`${course_dir}/apps/0002-beta/main.py`, "print('beta')\n");
        baml.fs.write(`${course_dir}/lessons/0002-beta.md`, `
            # Beta

            ### Complete ../outside.py Listing

            \`\`\`python
            print('beta')
            \`\`\`
        `);

        // Check mode detects mismatch on Lesson 1
        assert.equal(
            run_sync(CliOptions {
                root: course_dir,
                lesson: null,
                source: null,
                write: false,
            }),
            false,
        );

        // Write mode updates Lesson 1 and keeps Lesson 2 OK
        assert.equal(
            run_sync(CliOptions {
                root: course_dir,
                lesson: null,
                source: null,
                write: true,
            }),
            true,
        );

        // Re-running check mode passes
        assert.equal(
            run_sync(CliOptions {
                root: course_dir,
                lesson: null,
                source: null,
                write: false,
            }),
            true,
        );
        assert.contains(
            baml.fs.read(`${course_dir}/lessons/0001-alpha.md`),
            "def greet():\n    return 'hi'\n",
        )
    }
}
