import argparse
import ast
import os
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Dict, List, Any, Optional

# Optional notebook support
try:
    import nbformat
    _HAS_NBFORMAT = True
except ImportError:
    _HAS_NBFORMAT = False

# LLM support (new SDK only)
try:
    from google import genai as genai_client
    _HAS_GENAI = True
except ImportError:
    _HAS_GENAI = False


def clone_repo(repo_url: str, dest: Optional[str] = None) -> str:
    repo_name = repo_url.rstrip('/').split('/')[-1]
    if repo_name.endswith('.git'):
        repo_name = repo_name[:-4]

    parent = Path(dest) if dest else Path(tempfile.mkdtemp(prefix="repo_"))
    parent.mkdir(parents=True, exist_ok=True)
    dest_path = parent / repo_name

    if dest_path.exists():
        if (dest_path / '.git').exists():
            print(f"Destination {dest_path} already exists and is a git repo; reusing it.")
            return str(dest_path)
        else:
            i = 1
            while True:
                new_dest = dest_path.parent / f"{dest_path.name}_{i}"
                if not new_dest.exists():
                    dest_path = new_dest
                    break
                i += 1
            print(f"Destination already exists; cloning to {dest_path} instead.")

    print(f"Cloning {repo_url} → {dest_path}")
    try:
        subprocess.run(["git", "clone", repo_url, str(dest_path)], check=True, stdout=subprocess.DEVNULL)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"git clone failed") from e
    return str(dest_path)


def analyze_python_files(root_path: str) -> Dict[str, Any]:
    root = Path(root_path)
    modules = {}

    # Walk all .py files
    for p in root.rglob("*.py"):
        # Skip unwanted directories and test files
        if any(part in p.parts for part in ("venv", "site-packages", "tests")) or p.name.startswith("test_"):
            continue

        try:
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src)
        except (OSError, SyntaxError):
            continue

        functions = []
        classes = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                args = [arg.arg for arg in node.args.args]
                functions.append({"name": node.name, "args": args, "lineno": node.lineno})
            elif isinstance(node, ast.ClassDef):
                methods = []
                for c in node.body:
                    if isinstance(c, ast.FunctionDef):
                        methods.append({
                            "name": c.name,
                            "args": [a.arg for a in c.args.args],
                            "lineno": c.lineno
                        })
                classes.append({"name": node.name, "methods": methods, "lineno": node.lineno})

        rel = str(p.relative_to(root))
        modules[rel] = {"functions": functions, "classes": classes}

    # Handle notebooks
    if _HAS_NBFORMAT:
        notebooks_dir = root / "_notebooks"
        notebooks_dir.mkdir(exist_ok=True)

        for p in root.rglob("*.ipynb"):
            if any(part in p.parts for part in ("venv", "site-packages", "tests")):
                continue

            try:
                nb = nbformat.read(p, as_version=4)
                code_cells = [cell.source for cell in nb.cells if cell.cell_type == "code"]
                if not code_cells:
                    continue
                src = "\n\n".join(code_cells)
                script_file = notebooks_dir / f"{p.stem}.py"
                script_file.write_text(src, encoding="utf-8")
            except Exception:
                continue

            # Parse the extracted code (best-effort)
            try:
                tree = ast.parse(src)
            except SyntaxError:
                functions, classes = [], []
            else:
                functions, classes = [], []
                for node in tree.body:
                    if isinstance(node, ast.FunctionDef):
                        args = [arg.arg for arg in node.args.args]
                        functions.append({"name": node.name, "args": args, "lineno": node.lineno})
                    elif isinstance(node, ast.ClassDef):
                        methods = []
                        for c in node.body:
                            if isinstance(c, ast.FunctionDef):
                                methods.append({
                                    "name": c.name,
                                    "args": [a.arg for a in c.args.args],
                                    "lineno": c.lineno
                                })
                        classes.append({"name": node.name, "methods": methods, "lineno": node.lineno})

            rel = str(p.relative_to(root))
            modules[rel] = {"functions": functions, "classes": classes}

    return modules


def generate_pytest_skeletons(analysis: Dict[str, Any], repo_root: str) -> List[str]:
    repo_root = Path(repo_root)
    tests_dir = repo_root / "tests"
    tests_dir.mkdir(exist_ok=True)
    created = []

    for module_path, info in analysis.items():
        mod_stem = Path(module_path).stem
        target = tests_dir / f"test_{mod_stem}.py"
        if str(target) in created:
            continue

        # If it's a notebook-derived script and has no functions/classes, generate notebook runner only
        if module_path.startswith("_notebooks" + os.sep) and not info["functions"] and not info["classes"]:
            # Generate notebook runner test
            test_content = textwrap.dedent(f'''
import runpy
from pathlib import Path

def test_{mod_stem}_notebook_runs():
    p = Path(__file__).parent.parent / '_notebooks' / '{mod_stem}.py'
    runpy.run_path(str(p), run_name='__main__')
            ''').lstrip()
            target.write_text(test_content, encoding="utf-8")
            created.append(str(target))
            continue

        # Normal module: generate function/class tests
        module_import = module_path.replace("/", ".").replace("\\", ".")
        import_names = []
        tests = []

        for f in info["functions"]:
            import_names.append(f["name"])
            name = f["name"]
            args = f["args"]
            if not args:
                body = f"assert callable({name})\n    # TODO: add real test\n"
                tests.append(f"def test_{name}():\n    {body}")
            else:
                body = f"# TODO: test {name} with args {args}\n    assert callable({name})\n"
                tests.append(f"def test_{name}_placeholder():\n    {body}")

        for c in info["classes"]:
            import_names.append(c["name"])
            tests.append(
                f"def test_{c['name']}_exists():\n"
                f"    assert hasattr(__import__('{module_import}', fromlist=['{c['name']}']), '{c['name']}')\n"
            )

        if not import_names:
            continue  # Skip if nothing to import

        import_names_str = ", ".join(import_names[:6])
        tests_text = "\n\n".join(tests)
        content = f"""import pytest
from {module_import} import {import_names_str}

{tests_text}
"""
        target.write_text(content, encoding="utf-8")
        created.append(str(target))

    return created


def generate_readme(analysis: Dict[str, Any], out_path: str) -> Path:
    lines = ["# Generated README", "", "This README was generated automatically by `agentic_tool.py`.", ""]
    for module_path in sorted(analysis):
        info = analysis[module_path]
        lines.append(f"## `{module_path}`")
        if info["functions"]:
            lines.append("- Functions:")
            for f in info["functions"]:
                lines.append(f"  - `{f['name']}`({', '.join(f['args'])}) — line {f['lineno']}")
        if info["classes"]:
            lines.append("- Classes:")
            for c in info["classes"]:
                lines.append(f"  - `{c['name']}` — line {c['lineno']}")
                for m in c["methods"]:
                    lines.append(f"    - `{m['name']}`({', '.join(m['args'])}) — line {m['lineno']}")
        lines.append("")
    out_path = Path(out_path)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def ask_llm_to_generate_tests(repo_path: str, model_name: str = "gemini-2.5-flash") -> str:
    if not _HAS_GENAI:
        raise RuntimeError("Install 'google-genai' to use LLM features.")
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set.")

    analysis = analyze_python_files(repo_path)

    prompt_lines = [
        "You are a Python developer. Generate pytest unit tests for the following modules.",
        "Provide only valid Python code with test functions and necessary imports. Do not include explanation."
    ]
    for module_path, info in analysis.items():
        prompt_lines.append(f"Module: {module_path}")
        for f in info["functions"]:
            prompt_lines.append(f"  function {f['name']}({', '.join(f['args'])})")
        for c in info["classes"]:
            methods = ", ".join(m["name"] for m in c.get("methods", []))
            prompt_lines.append(f"  class {c['name']} with methods: {methods}")

    prompt = "\n".join(prompt_lines)
    print("Calling GenAI to generate tests...")

    max_retries = 3
    for attempt in range(max_retries):
        try:
            client = genai_client.Client(api_key=api_key)
            response = client.models.generate_content(model=model_name, contents=prompt)
            text = response.text
            break
        except Exception as e:
            error_str = str(e).lower()
            if ("503" in error_str or "overloaded" in error_str or "429" in error_str or "quota" in error_str) and attempt < max_retries - 1:
                wait = (2 ** attempt) * 10
                print(f"Rate limit detected, retrying in {wait}s... (attempt {attempt + 1}/{max_retries})")
                time.sleep(wait)
                continue
            raise RuntimeError(f"LLM call failed after {max_retries} attempts: {e}") from e

    # Extract code block if present
    if text and "```" in text:
        parts = text.split("```")
        for i in range(1, len(parts), 2):
            block = parts[i].strip()
            if block.startswith("python"):
                block = block[6:].strip()
            if "def test_" in block or "import pytest" in block:
                text = block
                break
    text = text.replace("```python", "").replace("```", "").strip()

    tests_file = Path(repo_path) / "tests" / "generated_by_llm.py"
    tests_file.parent.mkdir(exist_ok=True)
    tests_file.write_text(text, encoding="utf-8")
    return str(tests_file)


def main():
    parser = argparse.ArgumentParser(description="Clone a GitHub repo and generate basic pytest tests + README")
    parser.add_argument("repo", help="GitHub repo URL or local path")
    parser.add_argument("--out", help="Optional destination directory", default=None)
    parser.add_argument("--use-llm", action="store_true", help="Use Google GenAI to synthesize tests")
    parser.add_argument("--model", default="gemini-2.5-flash", help="LLM model to use")
    args = parser.parse_args()

    dest = os.path.abspath(args.repo) if os.path.isdir(args.repo) else clone_repo(args.repo, args.out)

    print("Analyzing Python files...")
    analysis = analyze_python_files(dest)
    print(f"Found {len(analysis)} Python modules to inspect")

    print("Generating pytest skeletons...")
    created_tests = generate_pytest_skeletons(analysis, dest)
    for t in created_tests:
        print("Wrote test:", t)

    if args.use_llm:
        if not _HAS_GENAI:
            print("LLM requested but 'google-genai' is not installed. Skipping.")
        else:
            try:
                llm_tests = ask_llm_to_generate_tests(dest, model_name=args.model)
                print("Wrote LLM-generated tests:", llm_tests)
            except Exception as e:
                print("LLM generation failed:", e)

    if not analysis:
        try:
            print("\nDiagnostic: top-level files")
            for entry in sorted(Path(dest).iterdir()):
                print(" -", entry.name)
        except Exception:
            pass

    readme_path = Path(dest) / "README_GENERATED.md"
    generate_readme(analysis, readme_path)
    print("Wrote README:", readme_path)

    print("\nSummary:")
    print(f"  Modules analyzed: {len(analysis)}")
    print(f"  Tests created: {len(created_tests)}")
    print("To run tests:")
    print("  pip install -r requirements.txt")
    print("  pytest")


if __name__ == "__main__":
    main()