import os
import subprocess
import sys
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="Agentic Repo Tool UI")
st.title("Agentic Repo Tool — Streamlit UI")

st.markdown(
    "A simple interface to run `agentic_tool.py` against a repository and display generated tests/README."
)

# Inputs
repo = st.text_input("Repository URL or local path", value="")
out_dir = st.text_input("Output directory (optional)", value="")
use_llm = st.checkbox("Use LLM (Gemini)", value=False)
model = st.text_input("LLM model", value="gemini-2.5-flash")
api_key = st.text_input("GOOGLE_API_KEY (optional)", type="password")

run_btn = st.button("Run generation")

if run_btn:
    if use_llm and not (api_key or os.environ.get("GOOGLE_API_KEY")):
        st.warning(
            "LLM requested but no `GOOGLE_API_KEY` provided. Set it here or in your environment and try again."
        )
        st.stop()

    if not repo.strip():
        st.error("Please provide a repository URL or local path.")
        st.stop()

    # Prepare environment
    env = os.environ.copy()
    if api_key:
        env["GOOGLE_API_KEY"] = api_key

    # Build command
    cmd = [sys.executable, "agentic_tool.py", repo.strip()]
    if out_dir.strip():
        cmd.extend(["--out", out_dir.strip()])
    if use_llm:
        cmd.extend(["--use-llm", "--model", model.strip()])

    st.info("Running agentic tool — this may take a minute.")
    with st.spinner("Processing..."):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                env=env,
                cwd=Path(__file__).parent  # Run from script directory
            )
        except Exception as e:
            st.error(f"Failed to run agentic_tool.py: {e}")
            st.stop()

    # Show output
    st.subheader("Tool Output")
    if result.stdout:
        st.text_area("stdout", result.stdout, height=200)
    if result.stderr:
        st.text_area("stderr", result.stderr, height=150, label_visibility="collapsed")

    if result.returncode != 0:
        st.error("Tool failed. See stderr above.")
        st.stop()

    # Try to infer cloned repo path
    cloned_path = None
    for line in result.stdout.splitlines():
        if "Cloning" in line and ("→" in line or "->" in line):
            try:
                cloned_path = line.split("→")[-1].strip() if "→" in line else line.split("->")[-1].strip()
                cloned_path = Path(cloned_path).resolve()
                break
            except Exception:
                pass

    # Fallback: if --out was given and repo is remote, guess path
    if not cloned_path and out_dir.strip() and not os.path.isdir(repo.strip()):
        try:
            repo_name = repo.strip().rstrip("/").split("/")[-1]
            if repo_name.endswith(".git"):
                repo_name = repo_name[:-4]
            guessed = Path(out_dir.strip()).resolve() / repo_name
            if guessed.exists():
                cloned_path = guessed
        except Exception:
            pass

    # Final fallback: if repo is local, use it
    if not cloned_path and os.path.isdir(repo.strip()):
        cloned_path = Path(repo.strip()).resolve()

    # Display results
    if cloned_path and cloned_path.exists():
        st.success(f"Repository processed at: `{cloned_path}`")

        # Show generated tests
        tests_dir = cloned_path / "tests"
        if tests_dir.exists():
            test_files = sorted(tests_dir.glob("test_*.py"))
            if test_files:
                st.subheader("Generated Tests")
                for test_file in test_files:
                    st.markdown(f"**`{test_file.name}`**")
                    try:
                        code = test_file.read_text(encoding="utf-8")
                        st.code(code, language="python")
                    except Exception:
                        st.caption("*(Could not read file)*")

        # Show generated README
        readme = cloned_path / "README_GENERATED.md"
        if readme.exists():
            st.subheader("Generated README")
            try:
                st.markdown(readme.read_text(encoding="utf-8"))
            except Exception:
                st.text("Could not read README_GENERATED.md")
        else:
            st.info("No README_GENERATED.md found.")
    else:
        st.warning("Could not locate processed repository. Check output above.")

st.markdown("---")
st.caption(
    "**Note**: Run this app from the `agentic-repo-tool` directory so `agentic_tool.py` is found. "
    "Use `streamlit run streamlit_app.py`."
)