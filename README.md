# agent-forge

Agent-matka, który przyjmuje zadania (automatyzacja biznesowa, kodowanie, research) i sam tworzy
wyspecjalizowane agenty. Każdy agent ma rodzica, budżet i limity egzekwowane przez harness,
więc samodzielność nie oznacza niekontrolowanej replikacji.

Projekt: dokument „Samoreplikujący się system agentów — projekt MVP”.

## Stan: etap 0 (szkielet)

Działa:
- pętla agenta na Claude (Sonnet 5.5 dla matki w wariancie Minimum; dzieci: Opus / Sonnet / Haiku 5.5),
- spawner: matka tworzy dziecko z **genomu** (cel, prompt, model, narzędzia, budżet, effort),
- **strażnik**: limit głębokości, liczby agentów, dzieci na rodzica, budżet dziecka z puli rodzica,
  dzienny budżet systemu, limit kroków, **kill switch**,
- rejestr SQLite: drzewo pochodzenia, koszty w USD, log zdarzeń, pytania do użytkownika,
- narzędzia: pliki w katalogu roboczym agenta, `ask_user`, `spawn_agent`,
  `run_claude_code` (`claude -p`), `run_codex` (`codex exec`).

Etap 1 (w toku):
- **sandbox Docker**: każde wywołanie `claude -p` / `codex exec` w osobnym, jednorazowym kontenerze
  (limit pamięci, CPU i procesów, bez uprawnień, tylko katalog roboczy agenta), kill switch zabija
  wszystkie kontenery agentów,
- **równoległe dzieci**: gdy matka zleca kilka niezależnych podzadań naraz, dzieci pracują
  równolegle; limity sprawdzane są atomowo, więc wyścig nie przekroczy limitu dzieci ani budżetu.

Etap 2:
- **panel web** (`forge panel`): zlecanie zadań, drzewo agentów na żywo z kosztami i raportami,
  odpowiadanie na pytania agentów, przycisk STOP (kill switch). Panel wymaga hasła
  (`FORGE_PANEL_USER`, `FORGE_PANEL_PASSWORD`).

Jeszcze nie ma: pamięć i skille, samomodyfikacja kodu, WhatsApp.

### Tryb docker

```bash
docker build -f Dockerfile.worker -t agent-forge-worker:latest .
# config.yaml: sandbox.mode: docker, mounts z logowaniem do Claude/Codex lub env: [ANTHROPIC_API_KEY]
```

## Uruchomienie lokalne

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
export ANTHROPIC_API_KEY=...     # albo: ant auth login
forge run "Zrób research 5 narzędzi do fakturowania w Polsce i zapisz porównanie" --budget 1
forge status                     # drzewo agentów i koszty
forge log                        # ostatnie zdarzenia
forge panel                      # panel web na http://127.0.0.1:8800 (ustaw FORGE_PANEL_USER/PASSWORD)
forge kill / forge unkill        # kill switch (plik data/KILL)
forge answer 3 "Polska"          # odpowiedź na pytanie agenta (gdy nie ma terminala)
pytest                           # testy bez wywołań API
```

## Docker

```bash
cp .env.example .env   # uzupełnij ANTHROPIC_API_KEY
docker compose run --rm forge run "..."
docker compose run --rm forge status
```

Claude Code i Codex w kontenerze korzystają z logowania z hosta (`~/.claude`, `~/.codex`).
Flagi wywołań są w `config.yaml` (`external`) i warto je sprawdzić z aktualną wersją CLI.

## Bezpieczniki (config.yaml)

| Limit | Domyślnie |
| --- | --- |
| głębokość drzewa | 3 |
| aktywni agenci | 6 |
| dzieci na agenta | 4 |
| budżet zadania | 0,5 USD (maks. 3) |
| budżet dzienny | 1,6 USD (ok. 50 USD / mies.) |
| kroki na agenta | 40 |

Dziecko nie może dostać „wrażliwych” narzędzi (`run_claude_code`, `run_codex`), których nie ma
rodzic, ani budżetu większego niż wolne środki rodzica.
