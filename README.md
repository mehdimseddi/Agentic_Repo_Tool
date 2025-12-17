# Agentic Repo Tool

This tool clones a GitHub repository, analyzes Python source files, generates basic `pytest` skeletons, and writes a generated README summarizing modules, functions and classes.

Usage:

1. Create a virtual environment and install dependencies:

# Agentic Repo Tool

This tool clones a GitHub repository, analyzes Python source files, generates basic `pytest` skeletons, and writes a generated README summarizing modules, functions and classes.

Usage:

1. Create a virtual environment and install dependencies:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1  # or use activate for cmd/bash
pip install -r requirements.txt
```

2. Run the tool against a repo URL:

```powershell
python agentic_tool.py https://github.com/owner/repo.git
```

3. Generated tests will appear in the `tests/` folder inside the cloned repo. A `README_GENERATED.md` will be created summarizing the code.

Notes:
- This generator creates skeleton tests and placeholders; review and add realistic assertions for your project.
- For private repos, ensure `git` has access (SSH keys or a credential helper).

Streamlit UI
------------

You can run a simple Streamlit interface to drive the tool and view generated files.

Start the UI from the `agentic-repo-tool` directory:

```powershell
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Provide the repository URL (or local path), optional output directory, and enable "Use LLM" if you set `GOOGLE_API_KEY` in your environment or paste it into the UI.

