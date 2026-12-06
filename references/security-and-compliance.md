# Security and compliance

A short control matrix. Tests live under `tests/`. Run all of them with `python -B tests/run_tests.py`.

| Control | How the skill meets it | Where it is tested |
|---|---|---|
| Least privilege | `allowed-tools` lists only Read plus one Bash pattern for the bundled script. No write, edit, web or other tools. | `tests/test_security.py` (SkillMdTests) |
| No network | The script imports no network, process or dynamic-code module; the import allowlist is enforced by source rules. | `tests/test_security.py` (import allowlist), `tests/test_cli.py` (NoNetworkTests) |
| Read-only on Claude files | Transcripts and ledgers are opened in binary read mode only; open modes are checked in source. | `tests/test_security.py` (open modes) |
| Writes only the analytics folder | Only the I/O module touches the file system, and only inside the analytics folder under the Claude folder. | `tests/test_security.py` (file system changes only in I/O), `tests/test_io.py` (AnalyticsDirTests) |
| No content storage | Text is dropped while parsing; only counts and short identifiers are kept. Canary strings in synthetic transcripts must never reach any output. | `tests/test_cli.py` (CanaryTests), `tests/test_agg.py` (PrivacyTests) |
| Fail-closed `store_content` | If the config sets `store_content` to true the script exits 2 and writes nothing. | `tests/test_cli.py` (ConfigTests) |
| Dashboard CSP and no script | The HTML is one file with a restrictive content security policy and no script element or external reference. | `tests/test_html.py` (TestSafetyShape) |
| Atomic writes | Each output is written to a temporary file and replaced in one step. | `tests/test_io.py` (AtomicWriteTests) |
| Symlink and junction refusal | A link, junction or reparse point in place of the Claude or analytics folder is refused (exit 2). | `tests/test_io.py` (IsLinkLikeTests, AnalyticsDirTests) |
| Skill folder hygiene | ASCII only, no bytecode or temporary files, no hidden characters. | `tests/test_security.py` (hygiene tests) |

## Reproducing a SkillSpector prediction

The sibling skill skillspector-reporter predicts findings without SkillSpector installed. From its folder:

```
python scripts/reporter.py check PATH-TO-THIS-SKILL --latest VERSION
```

Use `PATH-TO-THIS-SKILL` for the folder of this skill and `VERSION` for the current SkillSpector version. To compare with a real scan, save the SkillSpector JSON report and run `python scripts/reporter.py compare PATH-TO-THIS-SKILL REPORT-FILE`.

## Honest limits

A clean scan is not a guarantee. Static rules and tests lower the risk but cannot prove the absence of every issue, and the transcript format and scanner rules change over time. Re-run the tests and the scan after any change.
