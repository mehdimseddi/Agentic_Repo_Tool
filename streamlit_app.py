import os
import subprocess
import sys
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="Agentic Repo Tool UI")
st.title("Agentic Repo Tool — Streamlit UI")

st.markdown("A simple interface to run `agentic_tool.py` against a repository and display generated tests/README.")

repo = st.text_input("Repository URL or local path", value="")
out_dir = st.text_input("Output directory (optional)", value="")
use_llm = st.checkbox("Use LLM (Gemini)", value=False)
model = st.text_input("LLM model", value="gemini-2.5-flash")
api_key = st.text_input("GOOGLE_API_KEY (optional)", type="password")

run_btn = st.button("Run generation")

if run_btn:
    if use_llm and not (api_key or os.environ.get("GOOGLE_API_KEY")):
        st.warning("LLM requested but no `GOOGLE_API_KEY` provided; set it or uncheck Use LLM.")
    if repo.strip() == "":
        st.error("Please provide a repo URL or local path.")
    else:
        # Build environment for subprocess; pass API key if provided
        env = os.environ.copy()
        if api_key:
            env["GOOGLE_API_KEY"] = api_key

        # Use the same Python interpreter that runs Streamlit (sys.executable)
        cmd = [sys.executable, "agentic_tool.py", repo.strip()]
        if out_dir:
            cmd += ["--out", out_dir]
        if use_llm:
            cmd += ["--use-llm", "--model", model]

        st.info("Running agentic tool — this may take a minute.")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
        except FileNotFoundError as e:
            st.error(f"Error running Python or script: {e}")
        else:
            st.subheader("Tool output")
            st.code(proc.stdout + "\n\n" + proc.stderr)

            # Try to determine cloned path from stdout
            cloned = None
            for line in proc.stdout.splitlines():
                low = line.lower()
                if low.startswith("cloning ") and ("→" in line or "->" in line):
                    if "→" in line:
                        cloned = line.split("→")[-1].strip()
                    else:
                        cloned = line.split("->")[-1].strip()
                    break

            if not cloned and out_dir:
                cloned = out_dir

            if cloned:
                p = Path(cloned)
                if p.exists():
                    st.success(f"Repository available at: {cloned}")
                    tests = sorted(p.glob('tests/*.py'))
                    if tests:
                        st.subheader("Generated tests")
                        for t in tests:
                            st.markdown(f"**{t.name}** — {t.stat().st_size} bytes")
                            try:
                                st.code(t.read_text(encoding='utf-8'))
                            except Exception:
                                st.text("Could not read test file content.")
                    gen_readme = p / 'README_GENERATED.md'
                    if gen_readme.exists():
                        st.subheader("Generated README")
                        st.code(gen_readme.read_text(encoding='utf-8'))
                else:
                    st.warning(f"Expected cloned path does not exist: {cloned}")
            else:
                st.info("Could not determine cloned repository path — check tool output for the clone location.")

st.markdown("---")
st.markdown("**Notes:** run this Streamlit app from the `agentic-repo-tool` folder so `agentic_tool.py` is on PATH, or provide a full path to the script in the `cmd` variable inside this file.")
