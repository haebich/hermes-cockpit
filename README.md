# Hermes Cockpit

Ein Plugin für Hermes, das an einer Stelle zeigt, was gerade von dir gebraucht wird:

- **Wartet auf dich** – Rückfragen aller Agenten (aller Profile) mit Kontext-Panel und direkter Antwort
- **Themen**, **Nur du kannst** (Todos), **Agenten** (laufende Kanban-Karten), **Bilanz** (dezent, optional)
- **Instanz-Module** – beliebige Daten (Releases, deployte Versionen, Rechnungen …) als JSON, dargestellt
  mit festen Ansichten (`table`, `matrix`, `list`, `kpi`, `steps`)

Jede Hermes-Instanz hat ihre eigene `cockpit.yaml`; der Kern ist überall gleich.

## Aufbau

```
cockpit/                          → wird zu $HERMES_HOME/plugins/cockpit
  plugin.yaml, __init__.py        Hermes-Plugin: Hooks für automatische Rückfragen (ab 1.1.0)
  dashboard/manifest.json         Tab "Cockpit" im Web-Dashboard (/cockpit)
  dashboard/plugin_api.py         Backend, gemountet unter /api/plugins/cockpit/
  dashboard/dist/index.js|.css    Web-Dashboard-UI (generiert, kein Build-Step nötig)
  desktop/plugin.js               Seite /cockpit für die Hermes-Desktop-App (generiert)
  lib/cockpit_core/               gemeinsamer Python-Kern (Store, Config, Module, Zustellung)
  bin/cockpit                     CLI für Agenten
  modules/                        wiederverwendbare Modul-Skripte
  ui/                             Quellen der UI; scripts/build_ui.py erzeugt dist/ und desktop/
  examples/                       Beispiel-Configs und Daten
```

Die UI ist einmal geschrieben (`ui/core.js`, React über `createElement`, ohne JSX) und wird von
`scripts/build_ui.py` in zwei Hüllen verpackt: das Web-Dashboard-Bundle
(`window.__HERMES_PLUGIN_SDK__`, wie `hermes-achievements`) und das Desktop-Plugin
(`@hermes/plugin-sdk`, ESM). Kein npm, kein Bundler; die generierten Dateien sind eingecheckt.

## Wie Hermes das Plugin lädt (belegt am Hermes-Code, Zeilennummern Stand Dezember 2026)

| Was | Wo im Hermes-Quellcode |
|---|---|
| Discovery: `<plugins-root>/*/dashboard/manifest.json`; Roots = Launch-Home `plugins/`, Hermes-Root `plugins/`, gebündelte | `hermes_cli/web_server_dashboard.py` `_dashboard_plugin_search_dirs` (551–591), `_discover_dashboard_plugins` (748–796) |
| Profil-Plugins eines nicht gestarteten Profils (z. B. `ops`): eigenes `plugins/` + Root, eigenes `plugins.enabled`, eigener Plugin-Host | `hermes_cli/web_server_plugin_profiles.py` (Kopf 1–10, `_scan_profile_plugins` 71–82) |
| Backend nur, wenn Name in `plugins.enabled` (User-Plugins) | `web_server_dashboard.py` `_plugin_api_mount_skip_reason` (1000–1020) |
| Router-Datei: `manifest.api` relativ im `dashboard/`, Variable `router` (FastAPI `APIRouter`), Mount unter `/api/plugins/<name>/` | `web_server_dashboard.py` 526–548, 1302–1329 |
| Nachträglich aktivierte Plugins werden beim ersten Request hot-gemountet (kein Neustart nötig) | `web_server_dashboard.py` `_try_hot_mount_plugin_api` (1332–1371), `_PluginApiHotMount` (1386–1407) |
| Web-Tab-Position `after:<pfad>` | `web/src/App.tsx` `buildNavItems` (256–285) |
| Desktop-App lädt Plugins vom **eigenen** Rechner: `<HERMES_HOME>/desktop-plugins/<id>/plugin.js` (auch bei Remote-Gateway) | `apps/desktop/electron/fs-ipc.ts` 122–156 |
| `ctx.rest()` → `/api/plugins/<id>`, profilbezogen | `apps/desktop/src/api/plugins.ts` 67–88 |
| `host.request()` = Gateway-JSON-RPC | `apps/desktop/src/sdk/index.ts` 1457–1469 |
| Gültige Hooks (Kanban, Human-Input) | `hermes_cli/plugins.py` 155, 175, 190 |
| `kanban_task_blocked(task_id, board, assignee, run_id, profile_name, reason)` nach dem Commit; Block-Art steht in `tasks.block_kind` | `hermes_cli/kanban_db.py` `block_task` 3087–3174 (Hook 3173), `_fire_task_hook` 167 |
| `kanban_task_claimed` / `kanban_task_completed` | `hermes_cli/kanban_db.py` 2164 / 2705 |
| `on_kanban_task_updated(..., changed_fields)` nur für Feld-Edits/Neuzuweisung, **nicht** für Block/Unblock/Claim/Done/Archiv | `hermes_cli/kanban_db.py` `notify_task_updated` 213–230 |
| Unblock und Archivieren feuern **keinen** Hook | `hermes_cli/kanban_db.py` `unblock_task` 3519, `archive_task` 3751 |
| `on_human_input_request` / `_resolved(kind, request_id, session_id, session_key, platform, prompt[, outcome])`, `prompt` force-redacted, keine Choices, nie die Antwort | `approval/human_input_hooks.py` 61–72, clarify: `tools/clarify_tool.py` 144 |

## Installation auf einer Instanz

1. Als nachverfolgtes Git-Plugin installieren (Updates dann mit `hermes plugins update cockpit` oder
   automatisch über `plugins.auto_apply`):
   ```bash
   hermes plugins install haebich/hermes-cockpit --enable
   ```
2. Backend aktivieren – in `$HERMES_HOME/config.yaml` unter `plugins.enabled` den Eintrag `cockpit`
   ergänzen:
   ```yaml
   plugins:
     enabled:
       - cockpit
   ```
   Ein Gateway-Neustart ist laut Code nicht nötig (Hot-Mount beim ersten Request, Enable-Listen
   werden je Request gelesen). Erscheint der Tab im Web-Dashboard nicht, hilft ein Neustart des
   `hermes serve`-Prozesses.
3. Konfiguration anlegen:
   ```bash
   mkdir -p "$HERMES_HOME/cockpit/data"
   cp "$HERMES_HOME/plugins/cockpit/examples/generic.yaml" "$HERMES_HOME/cockpit/cockpit.yaml"
   ```
4. **Desktop-App** (auch wenn sie per Remote mit dem Gateway verbunden ist): auf dem Rechner mit der
   App `desktop/plugin.js` nach `~/.hermes/desktop-plugins/cockpit/plugin.js` kopieren. Die App lädt
   den Ordner automatisch (sonst ⌘K → „Reload desktop plugins“). Die Seite heißt „Cockpit“ in der
   Seitenleiste, in der Statusleiste erscheint die Zahl offener Fragen. Die Daten kommen per
   `ctx.rest` vom Gateway, daher muss Schritt 2 auf dem Gateway-Host erledigt sein.

## Konfiguration (`$HERMES_HOME/cockpit/cockpit.yaml`)

```yaml
instance: Acme               # Anzeige im Kopf
agent: lead                  # optional, Anzeige im Kopf
language: de                 # de | en
refresh: 2m                  # Abruf-Intervall der Seite (min. 15 s)
timezone: Europe/Berlin      # für "heute" in der Bilanz
ui: {accent: "#0f9488"}      # optional; ohne Wert gilt der Akzent des Host-Themes
inbox: {late_after: 8h, show_answered: 24h, id_prefix: F}
context: {chat_messages: 8, kanban_comments: 6, max_chars: 700, profiles_root: ""}
delivery:
  chat: rpc                  # rpc | composer | clipboard | off
  kanban: cli                # cli | api | off
  kanban_unblock: true
  author: cockpit
  hermes_bin: ""             # Pfad zu `hermes`, Standard: PATH
  message_prefix: "[Cockpit]"
kanban: {default_board: main, home: ""}   # home: Standard $HERMES_KANBAN_HOME bzw. Hermes-Root
modules:
  - core: inbox              # Kern-Module: inbox, topics, todo, agents, score
  - core: agents
    board: main
    assignees: [lead, qa]   # optional: diese immer zeigen (auch frei)
  - id: release              # Daten-Modul
    title: Release
    view: steps              # table | matrix | list | kpi | steps
    column: right            # left | right (Standard: inbox/topics links, Rest rechts)
    source:
      command: plugin:modules/release_progress.py --state release/state.yaml
      every: 1m              # Cache-Dauer
      timeout: 20s           # max. 120 s
```

Ein kaputtes Modul (falscher Eintrag, Skriptfehler, ungültiges JSON) wird als Fehlerkarte gezeigt,
der Rest des Cockpits bleibt nutzbar. Konfigurationsfehler erscheinen als Hinweisleiste.
Die Datei wird bei jedem Abruf neu gelesen.

### Datenquellen

- `file: <pfad>` – JSON-Datei relativ zu `$HERMES_HOME/cockpit/data/` (kein `..`, kein absoluter Pfad).
- `command: <argv>` – String oder Liste. Erstes Element:
  - `plugin:<pfad>` → Datei im Plugin-Ordner (z. B. `plugin:modules/release_progress.py`)
  - `scripts/x.py` (enthält `/` oder endet auf `.py`) → relativ zu `$HERMES_HOME/cockpit/`
  - sonst ein Programm aus `PATH`

  `.py`-Skripte laufen mit dem Python von Hermes. Arbeitsverzeichnis ist `cockpit/data/`; gesetzt
  werden `COCKPIT_HOME`, `COCKPIT_DATA`, `COCKPIT_MODULE_ID` und `PYTHONPATH` (mit `lib/`). Stdout muss
  JSON sein (max. 2 MB). Das Ergebnis wird im Speicher und unter `cockpit/cache/<id>.json` gecacht
  (stale-while-revalidate): Ist es älter als `every`, kommen sofort die gecachten Daten (`refreshing: true`)
  und der Lauf startet im Hintergrund; nur ohne jeden Cache wartet die Anfrage. „Aktualisieren“
  (`?force=true`) wartet auf einen frischen Lauf, die UI zeigt bis dahin die alten Daten mit Spinner.
  Schlägt ein Lauf fehl, zeigt das Cockpit die letzten gültigen Daten mit Hinweis.

  Die UI lädt zuerst `/config` (Layout steht sofort) und dann jedes Modul einzeln und parallel über
  `/modules/<id>`; ein langsames Modul zeigt bis dahin ein Skelett, Inbox und Themen erscheinen sofort.

### Modul-Schema (JSON, das ein Modul liefert)

Gemeinsam (optional): `title` (überschreibt den Titel), `meta` (Text rechts im Kopf), `sources` (Liste von
Quellen; im Kopf als „n Quellen“, vollständig im Tooltip), `updated_at` (Unix-Zeit). Status-Werte überall: `ok | warn | bad | info | idle`. Links nur `http(s)://`.

Eine **Zelle** ist ein String oder `{"text", "status"?, "note"?, "href"?, "highlight"?}`.
Volle 40-stellige Git-SHAs zeigt die Ansicht mit 7 Zeichen, der volle Wert steht im Tooltip.

| View | Schema |
|---|---|
| `table` | `{"columns": [{"key","label"} \| "key"], "rows": [{<key>: Zelle}]}` |
| `matrix` | `{"columns": ["DEV","STAGING","PROD"], "row_label"?: "App", "rows": [{"label","href"?, "cells": [Zelle, …] \| {<spalte>: Zelle}}]}` |
| `list` | `{"items": [{"title","text"?,"status"?,"meta"?,"href"?}]}` |
| `kpi` | `{"items": [{"label","value","unit"?,"status"?,"hint"?}]}` |
| `steps` | `{"groups": [{"label","version"?,"status"?,"meta"?,"href"?,"footer"?, "steps": [{"label","state","note"?}]}]}` oder `{"steps": […]}`; `state`: `done | now | todo | blocked | skipped` |

## Wiederverwendbare Module

### `modules/release_progress.py` – Release-Fortschritt je Komponente

Agenten pflegen eine kleine State-Datei (YAML oder JSON); jede Komponente hat eigene Version und eigenen
Stand, optional eigene Schritte.

```bash
M=$HERMES_HOME/plugins/cockpit/modules/release_progress.py
cd $HERMES_HOME/cockpit/data
$M init --state release/state.yaml --title "Release v2.4.0 / v1.9.0" \
   --component Backend=v2.4.0 --component Frontend=v1.9.0
$M set --state release/state.yaml --component Backend --step Test --note "0/12 dokumentiert"
$M set --state release/state.yaml --component Frontend --step "RC auf STAGING" --blocked
$M set --state release/state.yaml --component Frontend --complete
```

Standardschritte: Scope → Merged → RC auf STAGING → Test → Freigabe → PROD (`--steps` bzw. `steps:` je
Komponente überschreibt). Alles vor `current` gilt als erledigt; `done: [...]` setzt das explizit.
Beispiel: `examples/data/release/state.yaml`.

### `modules/github_deployed_versions.py` – deployte Versionen aus GitOps-Dateien

Liest je App × Umgebung eine Datei aus einem GitHub-Repo (Contents-API, `Accept:
application/vnd.github.raw`) oder aus einem lokalen Checkout (`local_root`) und zieht die Version per
Schlüsselpfad (`image.tag`, `images[0].newTag`) oder Regex (eine Gruppe). Ergebnis: `matrix`.
`compare_to: PROD` hebt abweichende Versionen hervor. Das Token kommt aus der Env-Variable, deren Name
in `token_env` steht; es wird nie ausgegeben. Beispiel mit Platzhaltern: `examples/data/deployments.yaml`.

## CLI für Agenten (`bin/cockpit`)

Speicherort: `--home` > `$COCKPIT_HOME` > Pfad in `$HERMES_HOME/cockpit-home` > `$HERMES_HOME/cockpit`.
Damit Agenten anderer Profile in **dieselbe** Inbox schreiben, entweder `COCKPIT_HOME` setzen oder
in deren `$HERMES_HOME` eine Datei `cockpit-home` mit dem Pfad der gemeinsamen Inbox anlegen. Alle
Schreibzugriffe laufen unter Datei-Lock, IDs (`F-1`, `F-2`, …) sind eindeutig.

```bash
cockpit ask --topic release-240 --title "Tickets vor dem Release-Test auf STAGING verschieben?" \
  --context-file /tmp/ctx.md \
  --option "*Ja, nach bestandenem Release-Test::Tickets bleiben bis dahin auf DEV" \
  --option "Ja, sofort::Tester sehen sofort alle Tickets" \
  --option "Nein" \
  --link "Release-Karte=https://…"
cockpit list                       # offene Fragen (--status answered|all, --agent, --topic)
cockpit show F-23 --json
cockpit answer F-23 "im Chat mit A beantwortet" --option A   # Antwort kam auf anderem Weg
cockpit withdraw F-23 --reason "hat sich erledigt"
cockpit topic set release-240 --title "Release 2.4" --status warn --next "Release-Test läuft" \
  --link "RC Backend=https://github.com/…/pull/1"
cockpit todo add "Altes CI-Token widerrufen" --note "seit 10.12."
cockpit todo done T-3
cockpit todo ignore T-4            # wird nicht gemacht; verschwindet aus der Liste (reopen holt es zurück)
```

Quelle wird automatisch erkannt: in einem Kanban-Worker (`HERMES_KANBAN_TASK`/`HERMES_KANBAN_BOARD`)
als Karte, sonst mit `HERMES_SESSION_ID`/`HERMES_SESSION_PROFILE` als Chat. Überschreibbar mit
`--source chat|kanban|none --session-id --profile --task-id --board`. Komplett als JSON:
`cockpit ask --from-json frage.json`. Text für Agenten: `docs/agent-instructions.md`.

## Automatische Rückfragen (Hooks)

Ab 1.1.0 registriert das Plugin Hermes-Hooks. Sie sind ein **Sicherheitsnetz**, falls ein Agent vergisst,
`cockpit ask` aufzurufen; gute Fragen mit Optionen und Empfehlung bleiben Aufgabe des Agenten.

```yaml
hooks:                     # in der cockpit.yaml des Ziel-Cockpits, je Aufruf neu gelesen
  kanban_blocked: true     # Auto-Frage, wenn eine Karte mit kind=needs_input blockiert
  clarify_mirror: false    # clarify-Rückfragen im Chat zusätzlich im Cockpit zeigen
  auto_close: true         # Auto-Fragen schließen, wenn die Karte nicht mehr blockiert ist
```

**Blockierte Karte → Auto-Frage.** Blockiert eine Karte mit `needs_input` (nicht `capability`,
`transient`, `dependency`), legt der Hook im Cockpit des **Assignee-Profils** eine Frage an: Titel =
erste Zeile des Block-Grunds (max. 140 Zeichen), Hintergrund = Karte + Block-Grund (gekürzt auf
`context.max_chars`) + „Automatisch aus Kartenblock erzeugt“, Quelle = Karte, keine Optionen (Freitext),
Markierung `automatisch`. Hat das Profil keine `cockpit.yaml`, passiert nichts. Die Antwort läuft über den
normalen Weg (Kommentar + Unblock).

**Dedupe.** Pro Karte gibt es höchstens eine offene Frage: Existiert schon eine (vom Agenten oder vom Hook),
legt der Hook keine an. Stellt der Agent danach selbst `cockpit ask` für dieselbe Karte, **übernimmt** er die
Auto-Frage (gleiche ID, Titel/Kontext/Optionen ersetzt). Eine Frage ohne Board zählt für jedes Board.

**Aufräumen.** Wird die Karte geclaimt oder erledigt (bzw. per Feld-Edit auf einen anderen Status gesetzt),
wird die Auto-Frage mit „Karte nicht mehr blockiert“ zurückgezogen. Hermes feuert bei **Unblock und Archiv
keinen Hook**; diese Fälle gleicht das Cockpit beim nächsten Laden der Inbox ab. Fragen, die der Agent selbst
gestellt hat, bleiben offen und werden nur mit „Karte nicht mehr blockiert“ markiert.

**clarify spiegeln (Standard aus).** Mit `clarify_mirror: true` erscheint eine clarify-Rückfrage
zusätzlich im Cockpit des Session-Profils (Quelle Chat). sudo, Passwort, Approval und MCP-Elicitation werden
nie gespiegelt. Gespeichert wird nur der von Hermes bereits redigierte Fragetext und die Session-ID. Wird im
Chat geantwortet, steht die Frage auf „im Chat beantwortet“; läuft sie ab oder wird abgebrochen, wird sie
zurückgezogen. **Grenzen:** Der Hook-Payload enthält keine Auswahl-Optionen (deshalb Freitext), und eine
Antwort im Cockpit löst den wartenden clarify **nicht** auf, sie geht als normale Nachricht in die Session.
Hermes hat dafür `clarify.respond` (Gateway-RPC mit `session_id`, `execution_generation`, `prompt_id`, Recht
`session:respond`, `gateway/session_authority.py` 1448); die dazu nötige `prompt_id` liefert nur der
Hook `on_session_prompt` (`gateway/session_prompt_hooks.py`), und das Plugin-Backend hat keine
Session-Verbindung. Das ist ein möglicher Ausbau über das Desktop-Plugin, nicht Teil von 1.1.0.

**Wo die Hooks laufen.** Ein Hook feuert in dem Prozess, der die Änderung schreibt (Worker des Assignees,
Gateway, CLI). Das Plugin muss deshalb in jedem Profil aktiviert sein (`plugins.enabled: [cockpit]`), dessen
Prozesse Karten blockieren oder clarify stellen. Jeder Handler fängt alle Fehler ab, loggt nur Hook-Name und
Fehlertyp, liest Boards nur mit `mode=ro` und schreibt nur die Inbox-Datei, ohne Netz.

## Antworten und Zustellung

`POST /answer` speichert Antwort und Zeit **immer** zuerst in der Inbox, dann wird zugestellt:

| Quelle | Weg | Beleg |
|---|---|---|
| Kanban-Karte | `hermes kanban --board <b> comment --author cockpit -- <id> <text>`, danach `unblock` falls die Karte `blocked` ist (öffentliche CLI). Alternativ `delivery.kanban: api` → `hermes_cli.kanban_db.add_comment/unblock_task` im Prozess (wie das gebündelte Kanban-Plugin; nicht Teil der veröffentlichten Plugin-API). | `hermes kanban comment --help`, `hermes_cli/kanban_db.py` `add_comment` (1635), `unblock_task` (3524) |
| Chat | Desktop-Plugin: `host.request('session.resume', {session_id, profile?})` → Laufzeit-ID → `host.request('prompt.submit', {session_id, text, queued: true, submission_id})`. Läuft gerade ein Turn, wird die Antwort dahinter eingereiht. Fallback: Chat öffnen + `host.composer.submit` (bzw. Entwurf), danach Zwischenablage. | `tui_gateway/methods_session.py` 940–975 (`profile`-Param 517–528), `tui_gateway/methods_prompt.py` 859–953 (`queued`), `apps/desktop/src/sdk/composer.ts` |
| Chat im Web-Dashboard | Das Dashboard-SDK hat keinen Gateway-RPC-Zugang: Antwort wird gespeichert und **in die Zwischenablage kopiert**, Status „in Zwischenablage – bitte im Chat einfügen“. | `web/src/plugins/sdk.d.ts` |
| ohne Quelle | nur gespeichert; der Agent liest sie mit `cockpit list --status answered`. | |

**Antworten sammeln:** Im Cockpit merkt eine gewählte Option bzw. getippter Text die Antwort nur vor
(bleibt über einen Reload erhalten, je Agent im `localStorage`). Die Leiste unten zeigt „n Antworten
vorgemerkt · Verwerfen · Alle senden“; „Sofort senden“ an der Frage schickt nur diese eine. „Alle senden“ ruft
`POST /answers` (`{"answers": [{"id", "option"?, "text"?}]}`): Alle Antworten werden gespeichert, dann
gebündelt zugestellt – Chat-Antworten derselben Session als **eine** Nachricht
(`[Cockpit] Antworten auf F-1, F-2` mit einem Block je Frage), mehrere Antworten an dieselbe Karte als
**ein** Kommentar (danach einmal `unblock`). Einzelne Antworten lesen sich wie bisher.

Der Zustellstatus steht an der Frage (`zugestellt`, `Zustellung ausstehend`, `in Zwischenablage`,
`als Entwurf`, `fehlgeschlagen`, `kommentiert, Unblock fehlgeschlagen`) und wird im UI angezeigt;
„Erneut zustellen“ ist im Panel möglich.

## Kontext-Panel

Klick auf eine Frage öffnet ein Seitenpanel: Hintergrund (`context_md`, sicheres Mini-Markdown ohne
rohes HTML; Links nur `http(s)`), Optionen mit Folgen und Empfehlung, Links und automatisch:

- **Chat**: die letzten N Nachrichten (User/Assistant, ohne Tool-Ausgaben, ohne Zwischen-Schritte mit
  Tool-Calls, ohne versteckte Nachrichten) vor dem Zeitpunkt der Frage aus der `state.db` des
  Quell-Profils (`<root>/profiles/<profil>/state.db`, nur lesend `mode=ro`), gekürzt auf `max_chars`.
- **Kanban**: Titel/Status der Karte und die letzten N Kommentare (Board-DB nur lesend).

## Sicherheit

- `cockpit.yaml` ist Betreiber-Konfiguration wie `config.yaml`: `command`-Module führen Programme als
  Hermes-User aus. Keine Shell (`shell=False`), Timeout max. 120 s, Pfade per `plugin:`/relativ ohne `..`.
- Hermes-Datenbanken (Kanban, `state.db`) werden nur mit `mode=ro` geöffnet. Schreibzugriffe auf Karten
  laufen über `hermes kanban` (bzw. bewusst `api`).
- Keine Secrets in Config oder Repo: Tokens nur über Env-Variablen (`token_env`), nie in Ausgaben.
- UI rendert Fremdtext nur als Text; Markdown ohne HTML, Links nur `http(s)://`, `rel="noopener noreferrer"`.
- Das Backend nutzt die Authentifizierung des Hermes-Dashboards; es gibt keine eigenen offenen Ports.

## Tests

```bash
# pytest ist nicht im Hermes-venv: einmalig in ein Verzeichnis installieren
python3 -m pip install --target /pfad/pytest-lib pytest   # HERMES_PYTHON=<hermes-venv>/bin/python setzen
# optional für die UI-Render-Tests (React 19 + happy-dom):
(mkdir -p /pfad/jsdeps && cd /pfad/jsdeps && npm init -y && npm i react@19 react-dom@19 happy-dom@15)

PYTEST_LIB=/pfad/pytest-lib COCKPIT_JS_DEPS=/pfad/jsdeps scripts/test.sh
```

`tests/test_integration_hermes.py` legt ein Wegwerf-Board mit dem echten Hermes-Code an und prüft
beide Kanban-Wege und die Auto-Frage aus einem echten `block_task(kind="needs_input")`; in delegierten Agent-Kontexten ist das durch den Kanban-Fence gesperrt und wird
übersprungen.

## Entwicklung

UI-Änderungen in `ui/` machen, dann `scripts/build_ui.py` ausführen (ein Test prüft, dass die
generierten Dateien aktuell sind).

## Changelog

**1.1.0**
- Plugin-Hooks: Auto-Frage im Assignee-Cockpit, wenn eine Karte mit `needs_input` blockiert; Dedupe pro Karte,
  `cockpit ask` übernimmt die Auto-Frage; Auto-Fragen schließen sich, wenn die Karte weiterläuft.
- Optionale Spiegelung von clarify-Rückfragen (`hooks.clarify_mirror`, Standard aus).
- Neue Config `hooks:` (`kanban_blocked`, `clarify_mirror`, `auto_close`) mit Validierung.
- Inbox: Markierung „automatisch“ und Hinweis „Karte nicht mehr blockiert“.
- Agent-Auswahl: Profile mit `cockpit-home`-Verweis auf das Cockpit eines anderen Profils erscheinen nicht doppelt.

**1.0.0** – erste öffentliche Version.
