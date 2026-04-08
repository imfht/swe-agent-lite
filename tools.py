import json
import subprocess
from pathlib import Path

from log_utils import truncate_output

# ── Tool Definitions (OpenAI format) ──────────────────────────────────────

BASH_TOOL = {
    "type": "function",
    "function": {
        "name": "bash",
        "description": "Run a shell command. Timeout: 120s.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command"}
            },
            "required": ["command"],
        },
    },
}

READ_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "Read file with line numbers. Default: first 100 lines.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path"},
                "offset": {"type": "integer", "description": "Start line (1-based)"},
                "limit": {"type": "integer", "description": "Number of lines"},
            },
            "required": ["path"],
        },
    },
}

EDIT_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "edit_file",
        "description": "Replace exact string in file. old_str must match exactly once.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path"},
                "old_str": {"type": "string", "description": "Exact string to replace"},
                "new_str": {"type": "string", "description": "Replacement"},
            },
            "required": ["path", "old_str", "new_str"],
        },
    },
}

SEARCH_CODE_TOOL = {
    "type": "function",
    "function": {
        "name": "search_code",
        "description": "Grep for pattern across files. Returns matching lines with paths and line numbers.",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regex pattern"},
                "path": {"type": "string", "description": "Directory to search (default: repo root)"},
                "include": {"type": "string", "description": "File glob filter (e.g. '*.py')"},
            },
            "required": ["pattern"],
        },
    },
}

ALL_TOOLS = [BASH_TOOL, READ_FILE_TOOL, EDIT_FILE_TOOL, SEARCH_CODE_TOOL]

# ── Tool Implementations ──────────────────────────────────────────────────


def execute_bash(command: str, cwd: str, timeout: int = 120, max_output: int = 16000) -> str:
    try:
        result = subprocess.run(
            command, shell=True, cwd=cwd,
            capture_output=True, text=True, timeout=timeout,
        )
        output = f"Exit code: {result.returncode}\n"
        if result.stdout:
            output += f"STDOUT:\n{result.stdout}\n"
        if result.stderr:
            output += f"STDERR:\n{result.stderr}\n"
        return truncate_output(output, max_output)
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out after {timeout} seconds."
    except Exception as e:
        return f"Error: {e}"


def execute_read_file(path: str, cwd: str, offset: int = 1, limit: int = 100, max_output: int = 3000) -> str:
    filepath = Path(path) if Path(path).is_absolute() else Path(cwd) / path
    if not filepath.exists():
        return f"Error: File not found: {filepath}"
    if not filepath.is_file():
        return f"Error: Not a file: {filepath}"
    try:
        lines = filepath.read_text(errors="replace").splitlines()
        total = len(lines)
        start = max(0, offset - 1)
        end = min(total, start + limit)
        numbered = [f"{i + 1:6d} | {lines[i]}" for i in range(start, end)]
        header = f"File: {filepath} ({total} lines total, showing {start + 1}-{end})\n"
        return truncate_output(header + "\n".join(numbered), max_output)
    except Exception as e:
        return f"Error reading file: {e}"


def execute_edit_file(path: str, old_str: str, new_str: str, cwd: str) -> str:
    filepath = Path(path) if Path(path).is_absolute() else Path(cwd) / path

    # Create new file
    if old_str == "":
        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(new_str)
        return f"Created new file: {filepath}"

    if not filepath.exists():
        return f"Error: File not found: {filepath}"

    content = filepath.read_text()
    count = content.count(old_str)

    if count == 0:
        # Show nearby content to help the model find the right string
        lines = content.splitlines()
        # Try to find partial matches
        first_line = old_str.splitlines()[0].strip() if old_str.strip() else ""
        hints = []
        if first_line:
            for i, line in enumerate(lines):
                if first_line in line:
                    start = max(0, i - 2)
                    end = min(len(lines), i + 3)
                    ctx = "\n".join(f"{j + 1:6d} | {lines[j]}" for j in range(start, end))
                    hints.append(ctx)
                if len(hints) >= 3:
                    break
        msg = f"Error: old_str not found in {filepath}."
        if hints:
            msg += f"\n\nPartial matches found near:\n" + "\n...\n".join(hints)
        return msg

    if count > 1:
        return f"Error: old_str found {count} times in {filepath}. Must match exactly once. Make old_str more specific."

    new_content = content.replace(old_str, new_str, 1)
    filepath.write_text(new_content)

    # Show context around the edit
    new_lines = new_content.splitlines()
    # Find where the edit was made
    edit_start_line = content[:content.index(old_str)].count("\n")
    new_str_lines = new_str.count("\n") + 1
    ctx_start = max(0, edit_start_line - 3)
    ctx_end = min(len(new_lines), edit_start_line + new_str_lines + 3)
    context = "\n".join(f"{i + 1:6d} | {new_lines[i]}" for i in range(ctx_start, ctx_end))

    return f"Successfully edited {filepath}.\nContext after edit:\n{context}"


def execute_find_files(pattern: str, cwd: str, path: str | None = None, max_results: int = 100) -> str:
    search_dir = Path(path) if path and Path(path).is_absolute() else Path(cwd) / (path or "")
    if not search_dir.exists():
        return f"Error: Directory not found: {search_dir}"
    try:
        results = sorted(search_dir.glob(pattern))
        # Filter out .git directory
        results = [r for r in results if ".git" not in r.parts[len(search_dir.parts):]]
        if not results:
            return f"No files matching '{pattern}' in {search_dir}"
        output_lines = [str(r.relative_to(search_dir)) for r in results[:max_results]]
        header = f"Found {len(results)} files"
        if len(results) > max_results:
            header += f" (showing first {max_results})"
        return header + ":\n" + "\n".join(output_lines)
    except Exception as e:
        return f"Error: {e}"


def execute_search_code(
    pattern: str, cwd: str, path: str | None = None, include: str | None = None, max_output: int = 16000
) -> str:
    search_path = path or cwd
    if not Path(search_path).is_absolute():
        search_path = str(Path(cwd) / search_path)
    cmd = ["grep", "-rn", "--color=never"]
    if include:
        cmd.extend(["--include", include])
    cmd.extend([pattern, search_path])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 1:
            return f"No matches found for pattern '{pattern}'"
        if result.returncode != 0:
            return f"Error: {result.stderr}"
        # Make paths relative to cwd
        lines = result.stdout.splitlines()
        relative_lines = []
        for line in lines:
            if line.startswith(cwd):
                line = line[len(cwd):].lstrip("/")
            relative_lines.append(line)
        output = "\n".join(relative_lines)
        return truncate_output(output, max_output)
    except subprocess.TimeoutExpired:
        return "Error: Search timed out after 30 seconds. Try a more specific pattern."
    except Exception as e:
        return f"Error: {e}"


# ── Dispatcher ────────────────────────────────────────────────────────────

TOOL_IMPLEMENTATIONS = {
    "bash": lambda args, cwd: execute_bash(args["command"], cwd),
    "read_file": lambda args, cwd: execute_read_file(
        args["path"], cwd, args.get("offset", 1), args.get("limit", 100)
    ),
    "edit_file": lambda args, cwd: execute_edit_file(
        args["path"], args["old_str"], args["new_str"], cwd
    ),
    "search_code": lambda args, cwd: execute_search_code(
        args["pattern"], cwd, args.get("path"), args.get("include")
    ),
}


def dispatch_tool(name: str, arguments: dict, cwd: str) -> str:
    impl = TOOL_IMPLEMENTATIONS.get(name)
    if impl is None:
        available = ", ".join(TOOL_IMPLEMENTATIONS.keys())
        return f"Error: Unknown tool '{name}'. Available tools: {available}"
    try:
        return impl(arguments, cwd)
    except Exception as e:
        return f"Error executing {name}: {e}"
