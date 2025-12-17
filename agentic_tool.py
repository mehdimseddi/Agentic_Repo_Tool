import argparse
import ast
import os
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path
import json
from typing import Optional

# Notebook handling
try:
    import nbformat
    _HAS_NBFORMAT = True
except Exception:
    _HAS_NBFORMAT = False

# Optional LLM imports; only used when `--use-llm` is passed and an API key is available
_HAS_GENAI = False
_GENAI_NEW = False
try:
    import google.genai as genai
    from PIL import Image
    _GENAI_NEW = True
    _HAS_GENAI = True
except Exception:
    _HAS_GENAI = False


def clone_repo(repo_url, dest=None):
    # Extract repo name from URL (e.g., "ISIM_Workshop" from ".../ISIM_Workshop.git")
    repo_name = repo_url.rstrip('/').split('/')[-1]
    if repo_name.endswith('.git'):
        repo_name = repo_name[:-4]

    if dest:
        parent = Path(dest)
        parent.mkdir(parents=True, exist_ok=True)
        # Create a subfolder named after the repo inside the provided dest
        dest_path = parent / repo_name
    else:
        dest_path = Path(tempfile.mkdtemp(prefix="repo_")) / repo_name

    # Handle existing folder: reuse if git repo, or append suffix
    if dest_path.exists():
        if (dest_path / '.git').exists():
            print(f"Destination {dest_path} already exists and is a git repo; reusing it.")
            return str(dest_path)
        else:
            # Append a numeric suffix to avoid collision
            i = 1
            while True:
                new_dest = dest_path.parent / f"{dest_path.name}_{i}"
                if not new_dest.exists():
                    dest_path = new_dest
                    break
                i += 1
            print(f"Destination already exists; cloning to {dest_path} instead.")

    print(f"Cloning {repo_url} -> {dest_path}")
    try:
        subprocess.run(["git", "clone", repo_url, str(dest_path)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"git clone failed: {e}")
    return str(dest_path)


def configure_genai_from_env(env_key: str = 'GOOGLE_API_KEY') -> Optional[str]:
    api_key = os.environ.get(env_key)
    if not api_key:
        return None
    if _HAS_GENAI:
        # google-genai supports genai.configure
        try:
            genai.configure(api_key=api_key)
        except Exception:
            # some client versions require client creation with key instead; fallback to env var
            os.environ.setdefault('GOOGLE_API_KEY', api_key)
    return api_key


def analyze_python_files(root_path):
    root_path = Path(root_path)
    modules = {}
    # Parse .py files
    for p in root_path.rglob('*.py'):
        if 'venv' in p.parts or 'site-packages' in p.parts or p.name.startswith('test_'):
            continue
        try:
            src = p.read_text(encoding='utf-8')
        except Exception:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        functions = []
        classes = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                args = [arg.arg for arg in node.args.args]
                functions.append({'name': node.name, 'args': args, 'lineno': node.lineno})
            if isinstance(node, ast.ClassDef):
                methods = []
                for c in node.body:
                    if isinstance(c, ast.FunctionDef):
                        methods.append({'name': c.name, 'args': [a.arg for a in c.args.args], 'lineno': c.lineno})
                classes.append({'name': node.name, 'methods': methods, 'lineno': node.lineno})
        rel = p.relative_to(root_path)
        modules[str(rel)] = {'functions': functions, 'classes': classes}
    # Parse .ipynb files (extract code cells) if nbformat is available
    if _HAS_NBFORMAT:
        for p in root_path.rglob('*.ipynb'):
            if 'venv' in p.parts or 'site-packages' in p.parts:
                continue
            try:
                nb = nbformat.read(p, as_version=4)
            except Exception:
                continue
            # concatenate code cells
            code_cells = []
            for cell in nb.cells:
                if cell.get('cell_type') == 'code':
                    code_cells.append(cell.get('source', ''))
            if not code_cells:
                continue
            src = '\n\n'.join(code_cells)
            # write a notebook-derived script so tests can import/run it later
            notebooks_dir = root_path / '_notebooks'
            try:
                notebooks_dir.mkdir(exist_ok=True)
                script_file = notebooks_dir / f"{p.stem}.py"
                script_file.write_text(src, encoding='utf-8')
            except Exception:
                script_file = None
            try:
                tree = ast.parse(src)
            except SyntaxError:
                # even if parsing fails, still add an entry pointing to the script
                functions = []
                classes = []
                rel = p.relative_to(root_path)
                modules[str(rel)] = {'functions': functions, 'classes': classes}
                continue
            functions = []
            classes = []
            for node in tree.body:
                if isinstance(node, ast.FunctionDef):
                    args = [arg.arg for arg in node.args.args]
                    functions.append({'name': node.name, 'args': args, 'lineno': node.lineno})
                if isinstance(node, ast.ClassDef):
                    methods = []
                    for c in node.body:
                        if isinstance(c, ast.FunctionDef):
                            methods.append({'name': c.name, 'args': [a.arg for a in c.args.args], 'lineno': c.lineno})
                    classes.append({'name': node.name, 'methods': methods, 'lineno': node.lineno})
            rel = p.relative_to(root_path)
            modules[str(rel)] = {'functions': functions, 'classes': classes}
    return modules


_DEF_TEST_TEMPLATE = """
import pytest
from {module_import} import {import_names}

{tests}
"""


def _mk_test_for_function(module_import, func):
    name = func['name']
    args = func['args']
    safe_name = name
    if len(args) == 0:
        body = f"assert callable({name})\n    # TODO: call {name}() with realistic args and assert behavior\n"
        test = f"def test_{safe_name}():\n    {body}"
    else:
        body = f"# TODO: {name} has args {args} — write realistic test inputs\n    assert callable({name})\n"
        test = f"def test_{safe_name}_placeholder():\n    {body}"
    return test


def generate_pytest_skeletons(analysis, repo_root):
    repo_root = Path(repo_root)
    tests_dir = repo_root / 'tests'
    tests_dir.mkdir(exist_ok=True)
    created = []
    for module_path, info in analysis.items():
        mod_stem = Path(module_path).stem
        module_import = module_path.replace('/', '.').replace('\\', '.')
        import_names = []
        tests = []
        for f in info['functions']:
            import_names.append(f['name'])
            tests.append(_mk_test_for_function(module_import, f))
        for c in info['classes']:
            import_names.append(c['name'])
            tests.append(f"def test_{c['name']}_exists():\n    assert hasattr(__import__('{module_import}', fromlist=['{c['name']}']), '{c['name']}')\n")
        # If there are no importable names, but a notebook-derived script exists, create a fallback test
        if not import_names:
            nb_script = repo_root / '_notebooks' / f"{mod_stem}.py"
            if nb_script.exists():
                tests = [
                    textwrap.dedent(f"""
                    import runpy
                    from pathlib import Path

                    def test_{mod_stem}_notebook_runs():
                        p = Path(__file__).parent.parent / '_notebooks' / '{mod_stem}.py'
                        runpy.run_path(str(p), run_name='__main__')
                    """)
                ]
            else:
                continue
        import_names_str = ', '.join(import_names[:6])
        tests_text = '\n\n'.join(tests)
        content = _DEF_TEST_TEMPLATE.format(module_import=module_import, import_names=import_names_str, tests=tests_text)
        target = tests_dir / f"test_{mod_stem}.py"
        # Avoid duplicate creation for notebooks with same stem
        if str(target) not in created:
            target.write_text(content, encoding='utf-8')
            created.append(str(target))
    return created


def generate_readme(analysis, out_path):
    lines = ["# Generated README", "", "This README was generated automatically by `agentic_tool.py`.", ""]
    for module_path, info in sorted(analysis.items()):
        lines.append(f"## `{module_path}`")
        if info['functions']:
            lines.append("- Functions:")
            for f in info['functions']:
                lines.append(f"  - `{f['name']}`({', '.join(f['args'])}) — line {f['lineno']}")
        if info['classes']:
            lines.append("- Classes:")
            for c in info['classes']:
                lines.append(f"  - `{c['name']}` — line {c['lineno']}")
                if c['methods']:
                    for m in c['methods']:
                        lines.append(f"    - `{m['name']}`({', '.join(m['args'])}) — line {m['lineno']}")
        lines.append("")
    out_path = Path(out_path)
    out_path.write_text('\n'.join(lines), encoding='utf-8')
    return out_path


def ask_llm_to_generate_tests(repo_path: str, model_name: str = 'gemini-2.5-flash'):
    if not _HAS_GENAI:
        raise RuntimeError('google.genai (google-genai) and Pillow must be installed to use LLM features')
    # Create a simple prompt describing repository structure and asking for pytest examples
    analysis = analyze_python_files(repo_path)
    prompt_lines = [
        'You are a Python developer. Generate pytest unit tests for the following modules.',
        'Provide only valid Python code with test functions and necessary imports. Do not include explanation.'
    ]
    for module_path, info in analysis.items():
        prompt_lines.append(f"Module: {module_path}")
        for f in info['functions']:
            prompt_lines.append(f"  function {f['name']}({', '.join(f['args'])})")
        for c in info['classes']:
            prompt_lines.append(f"  class {c['name']} with methods: {', '.join([m['name'] for m in c.get('methods',[])])}")

    prompt = '\n'.join(prompt_lines)

    print('Calling GenAI to generate tests...')
    text = None
    import time

    # Retry with exponential backoff for rate limit errors
    max_retries = 3
    for attempt in range(max_retries):
        try:
            # google-genai uses Client().models.generate_content(model=..., contents=...)
            from google import genai as genai_client
            client = genai_client.Client(api_key=os.environ.get('GOOGLE_API_KEY'))
            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )
            # Extract text from response
            text = response.text
            break  # Success
        except Exception as e1:
            error_str = str(e1).lower()
            # Check for rate limit or overload errors
            if ('503' in error_str or 'overloaded' in error_str or '429' in error_str or 'quota' in error_str) and attempt < max_retries - 1:
                wait_time = (2 ** attempt) * 5  # 5s, 10s, 20s
                print(f'Rate limit/overload detected, retrying in {wait_time}s... (attempt {attempt + 1}/{max_retries})')
                time.sleep(wait_time)
                continue
            # Fallback: try the older google-generativeai style API
            try:
                import google.generativeai as genai_old
                genai_old.configure(api_key=os.environ.get('GOOGLE_API_KEY'))
                model = genai_old.GenerativeModel(model_name)
                response = model.generate_content([prompt])
                text = response.text
                break  # Success
            except Exception as e2:
                if attempt == max_retries - 1:
                    raise RuntimeError(f'LLM call failed after {max_retries} attempts. Primary: {e1}. Fallback: {e2}')
                else:
                    print(f'Both APIs failed, retrying... (attempt {attempt + 1}/{max_retries})')
                    time.sleep((2 ** attempt) * 3)
                    continue

    # Try to extract code block if present
    if text:
        if '```' in text:
            parts = text.split('```')
            # find the code block likely in the first triple backticks
            for i in range(1, len(parts), 2):
                block = parts[i]
                if 'pytest' in block or 'def test_' in block:
                    text = block
                    break
        # strip common markdown fencing if present
        text = text.replace('```python', '').replace('```', '').strip()

    tests_file = Path(repo_path) / 'tests' / 'generated_by_llm.py'
    tests_file.parent.mkdir(exist_ok=True)
    tests_file.write_text(text, encoding='utf-8')
    return str(tests_file)





def main():
    parser = argparse.ArgumentParser(description='Clone a GitHub repo and generate basic pytest tests + README')
    parser.add_argument('repo', help='GitHub repo URL (https://github.com/owner/repo.git) or local path')
    parser.add_argument('--out', help='Optional destination directory (will clone here)', default=None)
    parser.add_argument('--use-llm', action='store_true', help='Use Google Generative AI (Gemini) to synthesize tests')
    parser.add_argument('--model', default='gemini-2.5-flash', help='LLM model to use when --use-llm is set')
    args = parser.parse_args()

    repo_source = args.repo
    dest = None
    if os.path.isdir(repo_source):
        dest = os.path.abspath(repo_source)
    else:
        dest = clone_repo(repo_source, args.out)

    print('Analyzing Python files...')
    analysis = analyze_python_files(dest)
    print(f'Found {len(analysis)} Python modules to inspect')

    print('Generating pytest skeletons...')
    created_tests = generate_pytest_skeletons(analysis, dest)
    for t in created_tests:
        print('Wrote test:', t)

    if args.use_llm:
        api_key = configure_genai_from_env()
        if not api_key:
            print('LLM requested but GOOGLE_API_KEY is not set in environment. Skipping LLM.')
        else:
            try:
                llm_tests = ask_llm_to_generate_tests(dest, model_name=args.model)
                print('Wrote LLM-generated tests:', llm_tests)
            except Exception as e:
                print('LLM generation failed:', e)

    # If no modules found, print a short diagnostic of repository contents
    if len(analysis) == 0:
        try:
            print('\nDiagnostic: repository file listing (top-level entries)')
            for entry in sorted(Path(dest).iterdir()):
                print(' -', entry.name)
        except Exception:
            pass

    readme_path = Path(dest) / 'README_GENERATED.md'
    generate_readme(analysis, readme_path)
    print('Wrote README:', readme_path)

    print('\nSummary:')
    print(f'  Modules analyzed: {len(analysis)}')
    print(f'  Tests created: {len(created_tests)}')
    print('To run tests:')
    print('  pip install -r requirements.txt')
    print('  pytest', '\n')


if __name__ == '__main__':
    main()
