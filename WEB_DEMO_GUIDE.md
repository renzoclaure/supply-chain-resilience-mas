# Web demonstration deployment guide

This Streamlit app is an optional presentation layer around the existing
`main.py` simulator. It does **not** replace the SimPy DES testbed, modify the
agents, or add observations to the frozen A/B experiment. It permits one active
demonstration run per server process.

## What the viewer can do

- Run the fixed-heuristic baseline without an API key or run the MAS with the
  server owner's OpenAI key.
- Follow printed SimPy events and agent activity while the run is executing.
- Review complete-run inventory curves, decision justifications, execution
  receipts, nearby physical events, service results, and a partial cost proxy.
- Switch between saved demonstration sessions. Outputs are placed in
  `outputs/web_demo/`, not in the experiment batch directory.

The decision-centered chart is descriptive. A change after an action is not
automatically caused by that action: demand, suppliers, normal replenishment,
and later decisions also affect inventory. Incomplete runs never receive
full-horizon KPIs in this viewer.

## Run locally before publishing

Use the project's verified Python 3.10 environment:

```powershell
conda activate supply_chain_ai
python -m pip install -r requirements.txt
python -m streamlit run web_demo_app.py
```

Streamlit prints a local URL, usually `http://localhost:8501`. Select the
baseline first. For a local MAS run, keep `OPENAI_API_KEY` in the ignored `.env`
file or configure it as a server environment variable. The browser never asks
an authorized viewer for a key. The first MAS run prepares the Chroma policy index
and may download the local embedding model; this can take noticeably longer
than later runs. The model itself also makes billable OpenAI requests.

Do not use `streamlit run` as proof that an online server has enough memory.
The local and hosted resource environments differ.

## Publish on Streamlit Community Cloud

1. Run `python package_web_demo.py` to create
   `dist/web_demo_deploy.zip`. Extract that ZIP and create a
   **private** GitHub repository from the extracted `supply_chain_web_demo`
   folder. The archive has an explicit source-file whitelist; review it before
   pushing. Do not upload `.env`,
   `.streamlit/secrets.toml`, `outputs/`, `chroma_db/`, `archive/`, or thesis
   documents. The project's `.gitignore` excludes these paths. Do not publish
   the full historical experiment output package as part of this app.

   A simple publishing workflow in Visual Studio Code is:

   - Open the extracted `supply_chain_web_demo` folder, not the ZIP and not the
     complete thesis workspace.
   - Sign in to GitHub from the Accounts menu in Visual Studio Code.
   - Open Source Control, select **Initialize Repository**, stage all 24
     whitelisted files, and commit them with a message such as
     `Initial private thesis web demo`.
   - Select **Publish Branch** and choose the private-repository option. A
     suitable repository name is `supply-chain-ai-thesis-demo`.
   - Open the new repository on GitHub and verify that `.env`, `outputs/`,
     `chroma_db/`, `archive/`, and `secrets.toml` are absent.

   Do not upload `web_demo_deploy.zip` as one file. GitHub and Streamlit need
   the extracted source files and directory structure.
2. In [Streamlit Community Cloud](https://share.streamlit.io/), create an app
   from that repository. Use `web_demo_app.py` as the entry point. The root
   `requirements.txt` includes the pinned Streamlit version and the simulation
   dependencies. Select **Python 3.10** in advanced settings while that version
   remains available; it is the version verified for this prototype.
3. In advanced settings, add the server secret (never commit this text):

   ```toml
   OPENAI_API_KEY = "your_separate_review_project_key"
   ```

4. Keep the app private and invite the reviewer's email address as a viewer.
   Test one baseline and then one MAS run yourself before sharing the URL. A
   private app still incurs provider costs when an authorized viewer starts a
   MAS run. Use a dedicated, small-budget OpenAI project/key and revoke the
   review key after the evaluation.

Community Cloud has changing resource limits, may put idle apps to sleep, and
uses ephemeral local storage. A cold app can therefore take time to restart,
rebuild the Chroma index, and re-download the embedding model. Saved web runs
may disappear after a restart or redeployment; download the run summary if it
matters. If the MAS run exceeds the free host's resources, deploy the same
Streamlit app on a host with sufficient memory and persistent storage. Do not
interpret a failed web run as an experimental result.

The official setup instructions are [deployment](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy),
[secrets management](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management),
[private sharing](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app),
and [resource limits](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app).

## How the new files fit together

```text
Authorized viewer's browser
    -> web_demo_app.py          Streamlit controls and read-only views
    -> web_demo_runner.py       One-run gate, isolated process, audit-file reader
    -> web_demo_job.py          Prepare the policy index, then call main.py
    -> main.py                  Existing SimPy twin and optional LangGraph MAS
    -> outputs/web_demo/        Separate demonstration sessions
```

`web_demo_reporting.py` draws figures directly from the recorded physical
trace and selects nearby events. It does not calculate counterfactual effects.
The CLI uses `--no-show`, so the Matplotlib window does not block web execution.

The one-run gate applies to one Python server process. It is not a distributed
job queue or a hard financial spending cap. This app is intended for a private,
single-reviewer demonstration, not a public multi-user service.
