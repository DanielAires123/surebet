# SureBet Monitor

Monitorização automática da tua conta [en.surebet.com](https://en.surebet.com) com **Playwright + Chromium**.  
Extrai Valuebets / Surebets dos presets guardados, valida a matemática, deduplica e envia alertas **Telegram**.

**Não** faz apostas. **Não** contorna CAPTCHA / Cloudflare. **Não** usa API SureBet.

## O que faz

A cada ~15 minutos (GitHub Actions):

1. Abre 1 Chromium headless  
2. Faz 1 login  
3. Para cada filtro em `filters.json`: abre `/surebets` ou `/valuebets`, seleciona o preset (`#filter_current_id`), espera resultados, faz parse do DOM  
4. Normaliza → valida → deduplica → Telegram (± screenshot)  
5. Guarda `state.json` na branch `bot-state`

Filtros default:

| Filtro | Tipo | Threshold |
|---|---|---|
| Surebets | surebet | lucro ≥ 1% |
| 0.5UN / 0.7UN / 1UN / MAX / Tugas | valuebet | overvalue ≥ 5% |

## Setup rápido

### 1. Repositório

1. Cria um repo no GitHub  
2. Faz push deste código para `main`

### 2. Telegram

1. No Telegram, fala com [@BotFather](https://t.me/BotFather) → `/newbot`  
2. Copia o **TELEGRAM_BOT_TOKEN**  
3. Envia uma mensagem ao teu bot  
4. Abre `https://api.telegram.org/bot<TOKEN>/getUpdates` e copia o **chat.id** → **TELEGRAM_CHAT_ID**  
   (ou usa um canal/grupo onde o bot seja admin)

### 3. Sessão (storage_state) — obrigatório no Actions

O login com password **falha no GitHub Actions** (`grecaptcha` não carrega).  
Exporta a sessão localmente (CAPTCHA manual OK) e mete o JSON em secret:

```bash
# local, com Chromium headed
python main.py --export-storage
```

1. Faz login no browser que abrir  
2. Quando vires **Sair**, o script grava `storage_state.json` e imprime um **base64**  
3. GitHub → **Settings → Secrets → Actions** → secret `SUREBET_STORAGE_STATE_B64` = esse base64 (uma linha)

Renova o secret quando a sessão expirar (Telegram: `AUTH_FAILED` / storage expired).

### 4. Secrets no GitHub

**Settings → Secrets and variables → Actions → New repository secret**

| Secret | Valor |
|---|---|
| `SUREBET_STORAGE_STATE_B64` | base64 de `python main.py --export-storage` |
| `SUREBET_USERNAME` | email SureBet (fallback local / se sessão expirar) |
| `SUREBET_PASSWORD` | password SureBet |
| `TELEGRAM_BOT_TOKEN` | token BotFather |
| `TELEGRAM_CHAT_ID` | id do chat |
| `TELEGRAM_ARBITRAGE_THREAD_ID` | tópico forum Arbitrage |
| `TELEGRAM_VALUEBET_THREAD_ID` | tópico forum Value Bets |

Nunca commits estes valores nem `storage_state.json`.

### 5. Configurar filtros

Edita `filters.json`. Cada filtro precisa de `surebet_filter_id` (o `value` do `<option>` no dropdown "Filtro" no site).

Para descobrir o ID: DevTools → `#filter_current_id` → `<option value="...">Nome</option>`.

### 6. Correr no Actions

1. **Actions → surebet-monitor → Run workflow**  
2. Primeiro teste: `dry_run=true`  
3. Ou com input vazio para run normal  
4. Para testar Telegram só: workflow local `python main.py --test-telegram` (com secrets no `.env`)

### 7. Local (opcional)

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
copy .env.example .env
# preenche .env
pytest -q
python main.py --test-telegram
python main.py --dry-run --filter valuebet_05un
python main.py --dry-run --headed --debug
```

### 8. Ativar schedule

Cron UTC `8,23,38,53 * * * *` (~15 em 15 min) no workflow.  
Confirma Actions enabled. Se **nunca** aparecer um run com event `schedule` (só `Manually run`), faz um push que altere `.github/workflows/surebet-monitor.yml` — o GitHub só (re)regista o cron depois disso.

## CLI

```text
python main.py
python main.py --dry-run
python main.py --debug
python main.py --filter valuebet_05un
python main.py --test-telegram
python main.py --headed
python main.py --export-storage   # login manual → storage_state.json + B64
```

## Branch bot-state

Runners são efémeros. O workflow grava só `state.json` (hashes / last odds / timestamps) na branch `bot-state`.  
**Sem** cookies, passwords ou `storage_state`.

## Validação

- **Valuebet:** `EV = odds × probability − 1`; compara com overvalue do site (tolerância 0.5pp)  
- **Arbitrage:** `Σ(1/odds) < 1 − ε` **e** mercados compatíveis (mesmo período/line/seleções complementares). Na dúvida → `unverified`

## Troubleshooting

| Sintoma | Causa / ação |
|---|---|
| **Schedule nunca corre** (0 runs `schedule`, só manuais) | Push a alterar o YAML do workflow para re-registar o cron. Cron é UTC. Delays de vários min são normais; slots todos skipados = cron não registado |
| **LOGIN FAILED** / **AUTH_FAILED** + grecaptcha | No Actions: usa `SUREBET_STORAGE_STATE_B64`. Local: `--export-storage` e renova o secret |
| **CAPTCHA DETECTED** | Site pediu CAPTCHA — o monitor **para**. Não há bypass. Espera / login manual / reduz frequência |
| **ANTI_BOT_DETECTED** | Mesmo: para sem contornar |
| **SELECTOR NOT FOUND** | Layout mudou — atualiza `surebet/selectors.py` com DevTools |
| **FILTER NOT FOUND** | `surebet_filter_id` inválido ou preset apagado na conta |
| **RESULTS TIMEOUT** | Tabela não estabilizou a tempo — rede lenta ou filtro a carregar |
| **PARSER HEALTH / LAYOUT CHANGED** | Há rows no DOM mas o parse falhou em massa — selectors desatualizados |
| **TELEGRAM ERROR** | Token/chat errados, bot sem acesso ao chat, ou rate limit |
| **BOT-STATE ERROR** | Permissões `contents: write` / branch protegida |

## Segurança

- Sem stealth plugins, fingerprint spoofing, CAPTCHA solvers, proxy rotation anti-ban  
- Screenshots só para Telegram/debug e são apagados após envio  
- `.env` está no `.gitignore`

## Estrutura

Ver `docs/superpowers/specs/2026-09-29-surebet-monitor-design.md` e o plano em `docs/superpowers/plans/`.

## Optional: publish Surebets to X via Buffer

Independent of Telegram, **off by default**, surebets, plus valuebets only from the filters listed in `X_VALUEBET_FILTERS` (empty = none). Separate daily budgets: `X_MAX_SUREBETS_PER_DAY` (20) and `X_MAX_VALUEBETS_PER_DAY` (10), within `X_MAX_POSTS_PER_DAY` (30).
Code lives in `xposter/`; the monitor only hands it the already-selected bets after all Telegram sends.

| Variable | Where | Default |
| --- | --- | --- |
| `BUFFER_API_KEY`, `BUFFER_CHANNEL_ID` | GitHub **Secrets** | – |
| `X_POSTING_ENABLED` | GitHub **Variable** | `false` |
| `X_DRY_RUN` | GitHub **Variable** | `true` (logs the text, posts nothing) |
| `X_MAX_POSTS_PER_DAY` | GitHub Variable | `25` |
| `X_MAX_API_REQUESTS_PER_MONTH` | GitHub Variable | `900` (Buffer Free = 1,000 / 30 days) |

Posting is paced: the daily cap is spread evenly over the UTC day (`X_PACING=true`) and the highest-profit surebet is always posted first. Optional floor: `X_MIN_PROFIT` (percent points, default off).

Recaps (`X_RECAPS`, default on): the first monitor run at or after 22:00 UTC posts a daily recap of what was published (Sundays also weekly, last day of the month also monthly). Figures are theoretical and say so; they use ~35 extra requests/month from a reserved headroom.

Card images (`X_IMAGES`, default on): each post is a short caption plus a rendered card (`xposter/cards/`) with the legs, stakes and profit; the full text goes in the image alt text. The PNG is uploaded **directly to Buffer** (`uploads.buffer.com`, nothing hosted by us). Uploads don't count against the 1,000-requests limit (own limits: 30/min, 300/h). Needs a Buffer API key created with the `assets:write` scope; optionally set `BUFFER_ORGANIZATION_ID` (otherwise looked up once and cached). Any failure (scope, rate limit, render, Buffer rejection) falls back to the plain text post. Preview cards: `python docs/x-cards/make_examples.py`.

Go live: set `X_POSTING_ENABLED=true`, check the `[X dry-run]` log lines, then set `X_DRY_RUN=false`.
Stop X only: set `X_POSTING_ENABLED=false` (Telegram is unaffected).
Dedupe and counters are stored in `state.json` (`bot-state` branch) under `x_publisher`.
