# agentic-mlops-infra-platform

Describe a prediction goal, approve the plan, and agents run a 12-step ML pipeline: check the data, train and compare two models, register and serve the winner, watch for drift, and compare a retrained model.

## Run it on your computer

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/), or Docker with Compose. No accounts are required.

1. Copy `.env.example` to `.env`. Set `OWNER_PASSWORD` (12 characters or more) and `DB_PASSWORD`. Use letters and digits only, and keep `DB_PASSWORD` the same after the first start.
2. Run `docker compose up --build`. The first build downloads several large packages and takes a few minutes.
3. Open http://127.0.0.1:18180 and sign in with the username `owner` and your `OWNER_PASSWORD`.
4. Choose **Predict churn**, then **Review approvals**, then **Approve and run**.

Stop with Ctrl+C. Your requests are kept for the next start. The owner signs in again after each restart.

## Share it with other people

Everything you make belongs to a **workspace**, and only its people can see it: requests, results, agent activity, approvals and spending. Switch or create workspaces at the top of the sidebar.

Open **People** and choose **Create invite link** to add someone. The link works once, for 7 days, and they choose their own username and password. There is no open sign-up. While the platform runs only on your computer, the link works only on your computer. You can cancel an invite that nobody has used.

Invited people change their password by choosing their name at the bottom of the sidebar. If someone forgets it, sign in as `owner`, open **People** and create a reset link for them. It works once, for 24 hours, and signs them out everywhere. Only the platform owner can do this. To change the owner's own password, edit `OWNER_PASSWORD` in `.env` and start again.

| Role | Can do |
|---|---|
| Viewer | Look at everything in the workspace |
| Member | Also make requests, and approve or stop runs |
| Owner | Also invite people, change roles and remove people |

Removing someone takes effect at once. A run they approved stops before its next step, and someone else can resume it.

The accounts in `.env` belong to the first workspace, so invite people there only if they may use them. Other workspaces use the sample database, the local registry and the fixed rules. When you create a workspace as `owner`, you can let it spend up to $1 on your AI key.

**Upgrading.** The first start after an update from a version without workspaces moves everything you have into the first workspace. Going back to the older version is not supported, so copy the data first if you may need to: `docker compose down`, then copy the `mlops-local_pg` and `mlops-local_runtime` volumes.

## Choose where the data comes from

Open **Integrations** to see each data source and what it can do. A workspace owner can switch with one click:

- **Sample database** is the default.
- **CSV file** holds the same sample table as a file, at `.local/files/rehearsal.subscriptions.csv` inside the app.
- **Tiger Data** appears in the first workspace once `TIGER_READ_DSN` is set.

Every run records where its data came from. An approval covers the source named in its plan, so if you switch before a run starts, the run waits until you switch back. For now each source has to hold the sample table exactly, because the registered model was trained on it.

To add a source in code, follow the note at the top of `api/connectors/source.py`. `checks/sources.py` runs the same tests against every source.

## Check whether your data can teach a prediction

Open **Data** to see every table the data source lets this workspace read, with column types and keys. Tables and columns the login has no right to read are not listed. Choose a table and **Allow and check** to find out:

- which column could be the outcome, and whether it is missing, always the same or not known yet
- which columns give the answer away, such as a cancellation date when you predict cancellation
- which dates the table covers
- missing, blank, repeated and wrongly stored values

You can choose another outcome or date and check again. The findings are common problems, not proof that the data is good.

To check a file of your own, switch the source to **CSV file** and choose **Add a CSV file** on the same page. Files can be up to 20 MB and 200 columns, and a workspace holds 20. Each workspace sees only its own. They are kept in the `runtime` volume until someone removes them.

A check reads at most 10,000 rows and doesn't keep them. A database also counts all rows and finds the first and last dates, if that takes under 15 seconds. The results hold counts, shares, column names and date ranges, no other contents. Nothing from this page is sent to an AI model. Runs still use the sample subscriptions.

## Connect your own Weights & Biases account

Any workspace owner can do this on **Integrations**, without touching `.env`:

1. Paste an API key from your W&B user settings. A key can do everything its user can, so for a team a service account's key is the safer choice.
2. Choose a team or account, a project, and optionally a registry collection for models. They have to exist in W&B already.
3. Look at who can see that place, and approve it.
4. If you want, run the four tests: tracking, upload, exact download and visibility. Tracking and upload each leave a small `connection-check` run in the project.
5. Allow the upload of the model in use, then choose **Upload and use for new runs**. Each run then downloads that exact version from W&B and compares every file before going on.

**Visibility.** Before every upload and download the app asks W&B who can see the place. If that differs from what an owner approved, nothing is transferred and runs wait until an owner approves it again. Making a project public in W&B is one example. Deleting a project and making another with the same name is another one.

**Replacing and disconnecting.** A new key is tried before the earlier one is deleted, and approvals stay. Disconnecting deletes the key here and returns to the default registry. What was uploaded stays in W&B. Delete old keys in W&B too, because the app can't.

Keys are encrypted in the database. The encryption key is in `.local/connections.key`, in the `runtime` volume, so back up both volumes together. If it is lost, enter the W&B key again. Only W&B's cloud is supported here, not a server of your own.

## Use your own accounts

Each account is optional and is used by the first workspace. Add it to `.env` and run `docker compose up` again.

| Setting | Without it | With it |
|---|---|---|
| `ANTHROPIC_API_KEY` or `GROQ_API_KEY` | Fixed rules approve each step. No AI is involved. | An AI model plans and reviews the steps, up to $5 in total for the whole platform. Anthropic uses Claude Haiku 4.5, Groq uses GPT-OSS 120B. |
| `TIGER_READ_DSN` | A bundled sample database holds the data. | The data is read from your Tiger Data service. |
| `WANDB_API_KEY` and `WANDB_PROJECT` | Models are registered on your computer. | Models and results are uploaded to your Weights & Biases project. |

**Groq** keys come from [console.groq.com](https://console.groq.com/keys). One pipeline run makes about 37 calls and takes a few minutes, because the app waits when it reaches Groq's per-minute limit. If your daily limit runs out, the run pauses and you can resume it later. See [your limits](https://console.groq.com/settings/limits).

**Tiger Data** must hold the sample table first. Load it once with a connection string that can write:

```sh
docker compose run --rm -e SAMPLE_WRITE_DSN="postgresql://..." app python -m api.sample
```

**Weights & Biases** in `.env` has to be set before the first start, because that is when the first model is registered. To switch later, reset the workspace.

**Reset.** `docker compose down -v` deletes all local requests, data and models, so the next start begins fresh. It does not touch your accounts.

## How it fits together

- `api/setup.py` prepares the platform: sample data, first model and its registration.
- `api/auth.py` signs people in. `api/workspaces.py` decides who may do what in which workspace.
- `api/connectors/source.py` defines what every data source must do.
- `api/ml/readiness.py` judges a table it has never seen. `api/connectors/data.py` feeds it.
- `api/registry/account.py` connects a workspace's own W&B account, and `api/registry/remote.py` talks to it in a separate process. `api/vault.py` encrypts its key.
- `api/settings.py` picks the data source, model registry and AI model for each workspace.
- `api/jobs/stages.py` holds the 12 steps, `api/agents/` the agents and their instructions.
- `web/ui/` holds the screens.

The sample data is synthetic. From period 7 on, the app counts background refreshes as sessions, so the first model stops finding cancellations. That is what the drift check and retraining pick up.

Checks that need no accounts: `python -m checks.local` (Python 3.12 with `api/requirements.txt`) and `npm --prefix web test`. `python checks/isolation.py` tests two people against each other's workspaces. `python checks/sources.py` tests the data sources. `python checks/discovery.py` tests finding and judging tables, with two unrelated datasets. `python checks/wandb_account.py` tests connecting a W&B account, against a stand-in or your own test server. All four need the database from `ops/compose up -d db` and `export PYTHONPATH="$PWD"`.

Original project notes: [hosted rehearsal](ops/README.md) · [pilot options](ops/PILOT.md) · [verification record](ops/VERIFICATION.md)
