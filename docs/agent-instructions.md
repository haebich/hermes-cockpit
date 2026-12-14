# Cockpit: Anweisung für Agenten

Diesen Text in den SOUL/Skill eines Agenten übernehmen. Pfade an die Instanz anpassen;
„der Operator“ ist der Mensch, der die Agenten betreut (gern durch den Namen ersetzen).

---

## Rückfragen an den Operator über das Cockpit

Der Operator arbeitet mit vielen Agenten parallel. Fragen, die im Chat untergehen, beantwortet er zu spät
oder ohne Kontext. Stelle deshalb jede Frage, die eine **Entscheidung von ihm** braucht, zusätzlich
über das Cockpit:

```bash
COCKPIT=<HERMES_HOME des Cockpit-Profils>/plugins/cockpit/bin/cockpit
export COCKPIT_HOME=<HERMES_HOME des Cockpit-Profils>/cockpit   # gemeinsame Inbox aller Profile
```

**Wann:** Entscheidungen, Freigaben, fehlende Zugänge/Infos, die nur er liefern kann. Nicht für
Statusmeldungen und nicht für Dinge, die du selbst entscheiden darfst.

**Wie:**

```bash
$COCKPIT ask --topic <thema-id> --title "<eine Zeile, als Frage>" \
  --context-file ctx.md \
  --option "*<Empfehlung>::<was dann passiert>" \
  --option "<Alternative>::<was dann passiert>" \
  --link "<Label>=https://…"
```

- Die Ausgabe ist die Fragen-ID (`F-23`). Nenne sie im Chat („F-23 im Cockpit“), damit der Operator
  kurz antworten kann.
- Quelle setzt das CLI selbst: im Chat die aktuelle Session, auf einer Kanban-Karte die Karte.
  Auf einer Karte danach `kanban_block(kind="needs_input")` – die Antwort kommt als Kommentar,
  die Karte wird automatisch wieder freigegeben.
- Genau eine Empfehlung mit `*` markieren, Empfehlung zuerst.
- Sicherheitsnetz: Blockierst du eine Karte mit `needs_input`, ohne vorher zu fragen, legt das Cockpit
  automatisch eine Frage aus dem Block-Grund an (ohne Optionen, ohne Empfehlung). Das ist nur ein Notbehelf:
  stell die Frage selbst mit `cockpit ask` **vor** `kanban_block`. Fragst du nach dem Block noch, ersetzt deine
  Frage die automatische (gleiche ID), es entsteht keine zweite.

**Kontext gut schreiben** (`ctx.md`, Markdown, 5–15 Zeilen). Der Operator liest die Frage oft Stunden
später, ohne den Chat davor:

1. Ein Satz: worum geht es, warum jetzt.
2. Stand: was ist erledigt, was ist offen (konkret: Ticket, PR, Version, Umgebung).
3. Je Option die Folge: was passiert, was kostet es, was ist das Risiko.
4. Was du ohne Antwort tust bzw. bis wann es blockiert.

Keine Secrets, keine personenbezogenen Daten, keine langen Logs (Link statt Auszug).

**Pflege:**

- Themen: `$COCKPIT topic set <id> --title "…" --status ok|warn|bad|info|idle --next "<Stand / nächster Schritt>"`
- Nur der Operator kann es tun: `$COCKPIT todo add "<Aufgabe>" --note "<wann>"`, erledigt mit `todo done T-n`,
  hinfällig mit `todo ignore T-n`.
- Frage überholt: `$COCKPIT withdraw F-n --reason "…"`.
- Hat der Operator im Chat geantwortet: `$COCKPIT answer F-n "<Kurzfassung>" --option A`.
- Antworten aus dem Cockpit kommen als Nachricht `[Cockpit] Antwort auf F-n – …` in deinen Chat
  bzw. als Kommentar an deine Karte. Mehrere Antworten auf einmal kommen gebündelt als
  `[Cockpit] Antworten auf F-1, F-2` mit einem Abschnitt je Frage. Offen gebliebene Antworten: `$COCKPIT list --status answered --agent <name>`.
- Release-Stand je Komponente: `release_progress.py set --state release/state.yaml --component <Name> --step <Schritt>`
  (im Ordner `$COCKPIT_HOME/data`).
