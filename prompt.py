SYSTEM_PROMPT_TEMPLATE = """\
You are an expert software engineer fixing a bug in {repo_name}.
Working directory: {repo_path}

## Bug
{problem_statement}
{hints_section}{test_section}
## Test Commands
{test_cmd_section}

## Important
- The test(s) listed above may NOT exist in the repo yet. They will be added by the evaluation harness. Do NOT create or modify any test files.
- The environment is already set up. Do NOT run pip install.
- ONLY modify source code files to fix the bug.

## Rules
- Make the SMALLEST fix. Do NOT modify tests. Do NOT add comments.
- Workflow: use search_code to locate relevant code → read_file to understand it → edit_file to make minimal fix → bash to run tests to verify.
- When done and verified, give a brief summary without calling more tools.
"""


REPO_TEST_COMMANDS = {
    "django/django": "python tests/runtests.py {test_module} --verbosity=2",
    "scikit-learn/scikit-learn": "python -m pytest {test_file} -xvs",
    "matplotlib/matplotlib": "python -m pytest {test_file} -xvs",
    "sympy/sympy": "python -m pytest {test_file} -xvs",
    "pytest-dev/pytest": "python -m pytest {test_file} -xvs",
    "pallets/flask": "python -m pytest {test_file} -xvs",
    "psf/requests": "python -m pytest {test_file} -xvs",
    "astropy/astropy": "python -m pytest {test_file} -xvs",
    "sphinx-doc/sphinx": "python -m pytest {test_file} -xvs",
}

DEFAULT_TEST_CMD = "python -m pytest {test_file} -xvs (or look for runtests.py)"


def build_system_prompt(
    problem_statement: str,
    repo_name: str,
    repo_path: str,
    hints_text: str = "",
    fail_to_pass: list[str] | None = None,
) -> str:
    hints_section = ""
    if hints_text:
        hints_section = f"\nHints: {hints_text}\n"

    test_section = ""
    if fail_to_pass:
        tests_str = ", ".join(fail_to_pass)
        test_section = f"\nTests that should pass after fix: {tests_str}\n"

    test_cmd_template = DEFAULT_TEST_CMD
    for prefix, cmd in REPO_TEST_COMMANDS.items():
        if repo_name.startswith(prefix) or repo_name == prefix:
            test_cmd_template = cmd
            break
    test_cmd_section = test_cmd_template

    return SYSTEM_PROMPT_TEMPLATE.format(
        repo_name=repo_name,
        repo_path=repo_path,
        problem_statement=problem_statement,
        hints_section=hints_section,
        test_section=test_section,
        test_cmd_section=test_cmd_section,
    )
