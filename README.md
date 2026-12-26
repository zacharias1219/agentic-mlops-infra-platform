# agentic-mlops-infra-platform

Describe a prediction goal, approve the plan, and agents run a 12-step ML pipeline: check the data, train and compare two models, register and serve the winner, watch for drift, and compare a retrained model.

## Run it on your computer

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/), or Docker with Compose. No accounts are required.

1. Copy `.env.example` to `.env`. Set `OWNER_PASSWORD` (12 characters or more) and `DB_PASSWORD`. Use letters and digits only, and keep `DB_PASSWORD` the same after the first start.
2. Run `docker compose up --build`. The first build downloads several large packages and takes a few minutes.
3. Open http://127.0.0.1:18180 and sign in with your `OWNER_PASSWORD`.
4. Choose **Predict churn**, then **Review approvals**, then **Approve and run**.

Stop with Ctrl+C. Your requests are kept for the next start. Sign in again after each restart.

## Use your own accounts

Each account is optional. Add it to `.env` and run `docker compose up` again.

| Setting | Without it | With it |
|---|---|---|
| `ANTHROPIC_API_KEY` or `GROQ_API_KEY` | Fixed rules approve each step. No AI is involved. | An AI model plans and reviews the steps, up to $5 in total. Anthropic uses Claude Haiku 4.5, Groq uses GPT-OSS 120B. |
| `TIGER_READ_DSN` | A bundled sample database holds the data. | The data is read from your Tiger Data service. |
| `WANDB_API_KEY` and `WANDB_PROJECT` | Models are registered on your computer. | Models and results are uploaded to your Weights & Biases project. |

**Groq** keys come from [console.groq.com](https://console.groq.com/keys). One pipeline run makes about 37 calls and takes a few minutes, because the app waits when it reaches Groq's per-minute limit. If your daily limit runs out, the run pauses and you can resume it later. See [your limits](https://console.groq.com/settings/limits).

**Tiger Data** must hold the sample table first. Load it once with a connection string that can write:

```sh
docker compose run --rm -e SAMPLE_WRITE_DSN="postgresql://..." app python -m api.sample
```

**Weights & Biases** has to be set before the first start, because that is when the first model is registered. To switch later, reset the workspace.

**Reset.** `docker compose down -v` deletes all local requests, data and models, so the next start begins fresh. It does not touch your accounts.

## How it fits together

- `api/setup.py` prepares a new workspace: sample data, first model and its registration.
- `api/settings.py` picks the data source, model registry and AI model from `.env`.
- `api/jobs/stages.py` holds the 12 steps, `api/agents/` the agents and their instructions.
- `web/ui/` holds the screens.

The sample data is synthetic. From period 7 on, the app counts background refreshes as sessions, so the first model stops finding cancellations. That is what the drift check and retraining pick up.

Checks that need no accounts: `python -m checks.local` (Python 3.12 with `api/requirements.txt`) and `npm --prefix web test`.

Original project notes: [hosted rehearsal](ops/README.md) · [pilot options](ops/PILOT.md) · [verification record](ops/VERIFICATION.md)
