// Cockpit UI core, shared by the web dashboard bundle and the desktop plugin.
// createCockpit(env) -> { App, OpenCount }
// env: { React, api(path, {method, body}), deliverChat?(client), copyText?(text), openExternal?(url),
//        sources?() -> {list: [{id, label}], current}, selectSource?(id) }
function createCockpit(env) {
  var React = env.React;
  var h = React.createElement;
  var useState = React.useState, useEffect = React.useEffect, useCallback = React.useCallback,
      useMemo = React.useMemo, useRef = React.useRef;

  // Each agent has its own cockpit; every request names the one currently shown.
  var AGENT_KEY = "cockpit.agent";
  var currentAgent = null;
  function call(path, opts) {
    if (currentAgent) path += (path.indexOf("?") < 0 ? "?" : "&") + "agent=" + encodeURIComponent(currentAgent);
    return env.api(path, opts);
  }
  function storedAgent() {
    try { return window.localStorage.getItem(AGENT_KEY); } catch (e) { return null; }
  }
  function storeAgent(name) {
    try { window.localStorage.setItem(AGENT_KEY, name); } catch (e) { /* private mode */ }
  }
  // Drafted answers survive a reload; one entry per agent cockpit.
  function loadDrafts(key) {
    try { return JSON.parse(window.localStorage.getItem("cockpit.drafts." + key) || "{}") || {}; } catch (e) { return {}; }
  }
  function saveDrafts(key, drafts) {
    try {
      if (Object.keys(drafts).length) window.localStorage.setItem("cockpit.drafts." + key, JSON.stringify(drafts));
      else window.localStorage.removeItem("cockpit.drafts." + key);
    } catch (e) { /* private mode */ }
  }
  function draftReady(d) { return !!(d && (d.option || (d.text || "").trim())); }

  var STRINGS = {
    de: {
      all: "Alle", agent: "Agent", source: "Instanz", refresh: "Aktualisieren", updated: "aktualisiert", next: "nächste in",
      loading: "Lädt …", empty: "Nichts offen.", open: "offen", late: "seit", ago: "vor",
      from: "von", chat: "Chat", card: "Karte", recommended: "Empfehlung", send: "Senden",
      replyTo: "Antwort an", answered: "Beantwortet", choose: "Wählen", context: "Hintergrund",
      options: "Optionen", links: "Links", history: "Verlauf davor", comments: "Letzte Kommentare der Karte",
      noHistory: "Kein Verlauf gefunden.", close: "Schließen", answer: "Antwort", redeliver: "Erneut zustellen",
      moduleError: "Modul nicht verfügbar", staleData: "Zeigt letzte gültige Daten – Aktualisierung fehlgeschlagen:",
      configErrors: "Konfiguration:", noTopics: "Keine Themen gepflegt.", noTodo: "Nichts für dich offen.",
      noAgents: "Keine aktiven Karten.", free: "frei", decisionsToday: "Entscheidungen heute",
      avgResponse: "Ø Antwortzeit", streak: "Tage in Folge alles am selben Tag beantwortet",
      blockedAgents: "Agenten blockiert", openQuestions: "offene Fragen", minutes: "min", hours: "h", days: "Tage",
      day: "Tag", sending: "Wird gesendet …", user: "Du", assistant: "Agent", recentlyAnswered: "Zuletzt beantwortet",
      board: "Board", questions: "Fragen", renderError: "Darstellungsfehler", topic: "Thema", source: "Quelle", status: "Status",
      sendNow: "Sofort senden", sendNowHint: "Nur diese Antwort jetzt senden", drafted: "vorgemerkt", sendAll: "Alle senden",
      discard: "Verwerfen", draftedOne: "Antwort vorgemerkt", draftedMany: "Antworten vorgemerkt", picked: "Gewählt",
      draftHint: "Auswahl und Text werden vorgemerkt und mit „Alle senden“ gemeinsam verschickt.", answersN: "Antworten",
      autoAsked: "automatisch", autoHint: "Automatisch aus Kartenblock erzeugt", cardUnblocked: "Karte nicht mehr blockiert",
      sources: "Quellen", ignore: "Ignorieren", ignoreHint: "Wird nicht gemacht – aus der Liste nehmen", ignoredN: "ignoriert", restore: "Wiederherstellen",
      delivery: {
        delivered: "zugestellt", client_pending: "Zustellung ausstehend", copied: "in Zwischenablage – bitte im Chat einfügen",
        drafted: "als Entwurf im Chat – bitte absenden", failed: "Zustellung fehlgeschlagen", stored: "gespeichert (Agent liest per CLI)",
        external: "außerhalb beantwortet", partial: "kommentiert, Unblock fehlgeschlagen", pending: "wird zugestellt"
      }
    },
    en: {
      all: "All", agent: "Agent", source: "Instance", refresh: "Refresh", updated: "updated", next: "next in",
      loading: "Loading …", empty: "Nothing open.", open: "open", late: "since", ago: "",
      from: "from", chat: "chat", card: "card", recommended: "Recommended", send: "Send",
      replyTo: "Reply to", answered: "Answered", choose: "Choose", context: "Background",
      options: "Options", links: "Links", history: "Conversation before", comments: "Latest card comments",
      noHistory: "No history found.", close: "Close", answer: "Answer", redeliver: "Deliver again",
      moduleError: "Module unavailable", staleData: "Showing last good data – refresh failed:",
      configErrors: "Configuration:", noTopics: "No topics yet.", noTodo: "Nothing waiting for you.",
      noAgents: "No active cards.", free: "idle", decisionsToday: "decisions today",
      avgResponse: "avg response", streak: "days in a row answered same day",
      blockedAgents: "agents blocked", openQuestions: "open questions", minutes: "min", hours: "h", days: "days",
      day: "day", sending: "Sending …", user: "You", assistant: "Agent", recentlyAnswered: "Recently answered",
      board: "Board", questions: "questions", renderError: "Render error", topic: "Topic", source: "Source", status: "Status",
      sendNow: "Send now", sendNowHint: "Send only this answer now", drafted: "drafted", sendAll: "Send all",
      discard: "Discard", draftedOne: "answer drafted", draftedMany: "answers drafted", picked: "Chosen",
      draftHint: "Choice and text are kept as a draft and sent together with “Send all”.", answersN: "answers",
      autoAsked: "auto", autoHint: "Created automatically from a card block", cardUnblocked: "Card no longer blocked",
      sources: "sources", ignore: "Ignore", ignoreHint: "Will not be done – remove from the list", ignoredN: "ignored", restore: "Restore",
      delivery: {
        delivered: "delivered", client_pending: "delivery pending", copied: "copied – paste it into the chat",
        drafted: "drafted in chat – please send", failed: "delivery failed", stored: "stored (agent reads via CLI)",
        external: "answered elsewhere", partial: "commented, unblock failed", pending: "delivering"
      }
    }
  };

  var STATUSES = { ok: 1, warn: 1, bad: 1, info: 1, idle: 1 };
  var STEP_STATES = { done: 1, now: 1, todo: 1, blocked: 1, skipped: 1 };

  function cls() {
    var out = [];
    for (var i = 0; i < arguments.length; i++) if (arguments[i]) out.push(arguments[i]);
    return out.join(" ");
  }
  function statusClass(s) { return "ck-dot ck-s-" + (STATUSES[s] ? s : "idle"); }
  function safeUrl(u) { return typeof u === "string" && /^https?:\/\//i.test(u) ? u : null; }
  function text(v) { return v === null || v === undefined ? "" : String(v); }

  function Link(props) {
    var url = safeUrl(props.href);
    if (!url) return h("span", null, props.children);
    return h("a", {
      href: url, target: "_blank", rel: "noopener noreferrer",
      onClick: function (e) {
        e.stopPropagation();
        if (env.openExternal) { e.preventDefault(); env.openExternal(url); }
      }
    }, props.children);
  }

  // Minimal, safe Markdown: text nodes only, no raw HTML.
  function inline(src, keyBase) {
    var nodes = [], rest = text(src), k = 0;
    var re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\((https?:\/\/[^)\s]+)\))|(https?:\/\/[^\s)]+)|(\*[^*\s][^*]*\*)/;
    while (rest.length) {
      var m = re.exec(rest);
      if (!m) { nodes.push(rest); break; }
      if (m.index > 0) nodes.push(rest.slice(0, m.index));
      var tok = m[0], key = keyBase + "-" + (k++);
      if (m[1]) nodes.push(h("code", { key: key }, tok.slice(1, -1)));
      else if (m[2]) nodes.push(h("strong", { key: key }, tok.slice(2, -2)));
      else if (m[3]) nodes.push(h(Link, { key: key, href: m[4] }, tok.slice(1, tok.indexOf("]"))));
      else if (m[5]) nodes.push(h(Link, { key: key, href: tok }, tok));
      else if (m[6]) nodes.push(h("em", { key: key }, tok.slice(1, -1)));
      rest = rest.slice(m.index + tok.length);
    }
    return nodes;
  }

  function Markdown(props) {
    var lines = text(props.source).replace(/\r\n/g, "\n").split("\n");
    var blocks = [], i = 0, key = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (/^```/.test(line)) {
        var code = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) { code.push(lines[i]); i++; }
        i++;
        blocks.push(h("pre", { key: key++ }, code.join("\n")));
        continue;
      }
      if (/^\s*$/.test(line)) { i++; continue; }
      if (/^#{1,6}\s/.test(line)) {
        blocks.push(h("h5", { key: key++ }, inline(line.replace(/^#+\s*/, ""), "h" + key)));
        i++;
        continue;
      }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
        var ordered = /^\s*\d+[.)]\s+/.test(line), items = [];
        while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
          items.push(h("li", { key: items.length }, inline(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, ""), "li" + key + "-" + items.length)));
          i++;
        }
        blocks.push(h(ordered ? "ol" : "ul", { key: key++ }, items));
        continue;
      }
      var para = [];
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^```/.test(lines[i]) && !/^#{1,6}\s/.test(lines[i]) &&
             !/^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) { para.push(lines[i]); i++; }
      blocks.push(h("p", { key: key++ }, inline(para.join(" "), "p" + key)));
    }
    return h("div", { className: "ck-md" }, blocks);
  }

  function useT(lang) { return STRINGS[lang] || STRINGS.de; }

  function age(ts, t) {
    if (!ts) return "";
    var s = Math.max(0, Date.now() / 1000 - Number(ts));
    if (s < 3600) return t.ago + " " + Math.max(1, Math.round(s / 60)) + " " + t.minutes;
    if (s < 86400) return t.ago + " " + Math.round(s / 3600) + " " + t.hours;
    var d = Math.floor(s / 86400);
    return t.late + " " + d + " " + (d === 1 ? t.day : t.days);
  }
  function clock(ts) {
    if (!ts) return "";
    var d = new Date(Number(ts) * 1000);
    return ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2);
  }
  function duration(seconds, t) {
    if (seconds === null || seconds === undefined) return "–";
    if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + " " + t.minutes;
    return (seconds / 3600).toFixed(1) + " " + t.hours;
  }
  function sourceLabel(src, t) {
    src = src || {};
    var who = src.agent || "?";
    if (src.type === "kanban") return t.from + " " + who + " · " + t.card + " " + text(src.task_id);
    if (src.type === "chat") return t.from + " " + who + " · " + t.chat;
    return t.from + " " + who;
  }
  function deliveryLabel(answer, t) {
    var d = (answer && answer.delivery) || {};
    return t.delivery[d.status] || d.status || "";
  }
  function deliveryTone(answer) {
    var s = answer && answer.delivery && answer.delivery.status;
    return s === "failed" ? "ck-bad" : (s === "copied" || s === "drafted" || s === "partial" || s === "client_pending") ? "ck-warn" : "";
  }

  class Boundary extends React.Component {
    constructor(props) { super(props); this.state = { error: null }; }
    static getDerivedStateFromError(error) { return { error: error }; }
    render() {
      if (this.state.error) {
        return h("div", { className: "ck-error" }, this.props.label + ": ", h("code", null, text(this.state.error.message || this.state.error)));
      }
      return this.props.children;
    }
  }

  // ---- core module views ----------------------------------------------------------------

  function QuestionRow(props) {
    var q = props.q, t = props.t, busy = props.busy;
    var draft = props.draft || {};
    var done = q.status !== "open";
    var ready = !!(draft.option || (draft.text || "").trim());
    function stop(e) { e.stopPropagation(); }
    return h("div", { className: cls("ck-q", done && "ck-done", ready && "ck-drafted"), onClick: function () { props.onOpen(q.id); } },
      h("div", null,
        h("div", { className: "ck-id" }, q.id),
        h("div", { className: cls("ck-age", q.late && "ck-late") }, age(q.asked_at, t))),
      h("div", null,
        h("h3", null, q.title, q.topic ? h("span", { className: "ck-topic" }, q.topic_title || q.topic) : null,
          q.auto ? h("span", { className: "ck-topic", title: t.autoHint }, t.autoAsked) : null),
        q.summary ? h("div", { className: "ck-ctx" }, q.summary) : null,
        q.card_unblocked && !done ? h("div", { className: "ck-ctx ck-warn" }, t.cardUnblocked) : null,
        done
          ? h("div", { className: cls("ck-delivery", deliveryTone(q.answer)) },
              t.answered + ": ", q.answer && q.answer.option ? q.answer.option + " – " + text(q.answer.option_label) + " " : "",
              q.answer && q.answer.text ? "„" + q.answer.text.slice(0, 120) + "“ " : "", "· ", deliveryLabel(q.answer, t))
          : h(React.Fragment, null,
              (q.options || []).length ? h("div", { className: "ck-opts", onClick: stop },
                q.options.map(function (o) {
                  var picked = draft.option === o.key;
                  return h("button", {
                    key: o.key, type: "button", disabled: busy, title: o.consequence || "", "aria-pressed": picked ? "true" : "false",
                    className: cls("ck-opt", o.recommended && "ck-rec", picked && "ck-picked"),
                    onClick: function () { props.onDraft(q, { option: picked ? null : o.key }); }
                  }, o.key + " · " + o.label, o.recommended ? h("span", { className: "ck-rec-tag" }, t.recommended) : null);
                })) : null,
              h("div", { className: "ck-reply", onClick: stop },
                h("input", {
                  value: draft.text || "", placeholder: t.replyTo + " " + ((q.source && q.source.agent) || "Agent") + " …",
                  "aria-label": t.answer + " " + q.id,
                  onChange: function (e) { props.onDraft(q, { text: e.target.value }); }
                }),
                h("button", {
                  type: "button", className: "ck-ghost", disabled: busy || !ready, title: t.sendNowHint,
                  onClick: function () { props.onAnswer(q, { option: draft.option, text: (draft.text || "").trim() }); }
                }, busy ? t.sending : t.sendNow))),
        h("div", { className: "ck-from" }, sourceLabel(q.source, t),
          ready && !done ? h("span", { className: "ck-draft-tag" }, t.drafted) : null)));
  }

  function InboxView(props) {
    var data = props.data, t = props.t, filter = props.filter, drafts = props.drafts || {};
    var match = function (q) { return !filter || q.topic === filter; };
    var open = (data.open || []).filter(match), answered = (data.answered || []).filter(match);
    if (!open.length && !answered.length) return h("div", { className: "ck-empty" }, t.empty);
    return h("div", null,
      open.map(function (q) {
        return h(QuestionRow, { key: q.id, q: q, t: t, busy: props.busy === q.id || props.busy === "*", draft: drafts[q.id],
          onOpen: props.onOpen, onAnswer: props.onAnswer, onDraft: props.onDraft });
      }),
      answered.length ? h("div", { className: "ck-sep" }, t.recentlyAnswered) : null,
      answered.map(function (q) { return h(QuestionRow, { key: q.id, q: q, t: t, busy: false, onOpen: props.onOpen, onAnswer: props.onAnswer, onDraft: props.onDraft }); }));
  }

  function TopicsView(props) {
    var t = props.t, items = (props.data.topics || []).filter(function (x) { return !props.filter || x.id === props.filter; });
    if (!items.length) return h("div", { className: "ck-empty" }, t.noTopics);
    return h("div", null, items.map(function (x) {
      return h("div", { className: "ck-t", key: x.id },
        h("span", { className: statusClass(x.status) }),
        h("div", null, h("b", null, x.title),
          x.open_questions ? h("span", { className: "ck-topic" }, x.open_questions + " " + t.open) : null,
          x.next ? h("div", { className: "ck-nx" }, x.next) : null),
        h("div", { className: "ck-links" }, (x.links || []).map(function (l, i) {
          return h(React.Fragment, { key: i }, i ? " · " : "", h(Link, { href: l.url }, l.label));
        })));
    }));
  }

  function TodoView(props) {
    var t = props.t, d = props.data;
    var sh = useState(false), showIgnored = sh[0], setShowIgnored = sh[1];
    var match = function (x) { return !props.filter || !x.topic || x.topic === props.filter; };
    var items = (d.items || []).filter(match), ignored = (d.ignored || []).filter(match);
    var count = d.ignored_count || 0;
    function row(x, isIgnored) {
      var label = x.text + (x.note ? " (" + x.note + ")" : "");
      return h("li", { key: x.id, className: cls(x.done && "ck-checked", isIgnored && "ck-ignored") },
        isIgnored ? h("span", { className: "ck-todo-mark", "aria-hidden": "true" }, "–")
          : h("input", { type: "checkbox", checked: !!x.done, "aria-label": x.text,
              onChange: function (e) { props.onTodo(x.id, e.target.checked ? "done" : "open"); } }),
        h("span", { className: "ck-todo-text" }, x.text),
        x.topic_title ? h("span", { className: "ck-topic ck-todo-tag" }, x.topic_title) : h("span"),
        x.note ? h("small", { className: "ck-todo-note" }, x.note) : h("span"),
        isIgnored
          ? h("button", { type: "button", className: "ck-link-btn ck-todo-act", onClick: function () { props.onTodo(x.id, "open"); },
              "aria-label": t.restore + ": " + label }, t.restore)
          : x.done ? h("span")
          : h("button", { type: "button", className: "ck-link-btn ck-todo-act", title: t.ignoreHint,
              onClick: function () { props.onTodo(x.id, "ignored"); }, "aria-label": t.ignore + ": " + label }, t.ignore));
    }
    return h("div", null,
      items.length ? h("ul", { className: "ck-todo" }, items.map(function (x) { return row(x, false); }))
        : h("div", { className: "ck-empty" }, t.noTodo),
      count ? h("div", { className: "ck-todo-foot" },
        h("button", { type: "button", className: "ck-link-btn", "aria-expanded": showIgnored ? "true" : "false",
          onClick: function () { setShowIgnored(!showIgnored); } }, count + " " + t.ignoredN)) : null,
      showIgnored && ignored.length ? h("ul", { className: "ck-todo ck-todo-ignored" }, ignored.map(function (x) { return row(x, true); })) : null);
  }

  function AgentsView(props) {
    var t = props.t, agents = props.data.agents || [];
    if (!agents.length) return h("div", { className: "ck-empty" }, t.noAgents);
    return h("div", { className: "ck-agents" }, agents.map(function (a) {
      var extra = a.counts && a.counts.blocked && a.status !== "warn" ? " · " + a.counts.blocked + " blocked" : "";
      return h("div", { className: "ck-ag", key: a.name },
        h("div", { className: "ck-name" }, h("span", { className: statusClass(a.status) }), a.name),
        h("div", { className: "ck-w", title: a.task ? a.task.id + " " + a.task.title : "" },
          a.task ? (a.status === "warn" ? "blocked: " : a.status === "idle" ? "ready: " : "") + a.task.title : t.free, extra));
    }));
  }

  function ScoreView(props) {
    var t = props.t, d = props.data;
    var items = [
      [d.answered_today, t.decisionsToday],
      [duration(d.avg_response_seconds, t), t.avgResponse],
      [d.streak_days, t.streak],
      [d.open, t.openQuestions]
    ];
    if (d.blocked_agents !== null && d.blocked_agents !== undefined) items.push([d.blocked_agents, t.blockedAgents]);
    return h("div", { className: "ck-kpis" }, items.map(function (it, i) { return h("span", { key: i }, h("b", null, text(it[0])), it[1]); }));
  }

  // ---- generic data views ---------------------------------------------------------------

  // Full git SHAs are noise in a table: show 7 characters, keep the full value as tooltip.
  function shortSha(value) {
    return text(value).replace(/\b[0-9a-f]{40}\b/gi, function (sha) { return sha.slice(0, 7); });
  }

  function Cell(props) {
    var c = props.cell;
    if (c === null || c === undefined) return h("span", { className: "ck-muted" }, "–");
    if (typeof c !== "object") c = { text: c };
    var full = text(c.text), short = shortSha(full);
    var label = c.href ? h(Link, { href: c.href }, short) : short;
    return h(React.Fragment, null,
      c.status ? h("span", { className: statusClass(c.status) }) : null,
      h("span", { className: cls("ck-cell", props.mono && "ck-ver", c.highlight && "ck-ver ck-new", short !== full && "ck-sha"),
        title: short !== full ? full : undefined }, label),
      c.note ? h("span", { className: "ck-note", title: text(c.note) }, text(c.note)) : null);
  }

  function TableView(props) {
    var d = props.data, cols = (d.columns || []).map(function (c) { return typeof c === "object" ? c : { key: c, label: c }; });
    if (!(d.rows || []).length) return h("div", { className: "ck-empty" }, props.t.empty);
    return h("div", { className: "ck-table-wrap" }, h("table", { className: "ck-table" },
      h("thead", null, h("tr", null, cols.map(function (c) { return h("th", { key: c.key }, text(c.label || c.key)); }))),
      h("tbody", null, d.rows.map(function (r, i) {
        return h("tr", { key: i }, cols.map(function (c) {
          return h("td", { key: c.key, "data-label": text(c.label || c.key) }, h(Cell, { cell: r[c.key] }));
        }));
      }))));
  }

  function MatrixView(props) {
    var d = props.data, cols = (d.columns || []).map(text);
    if (!(d.rows || []).length) return h("div", { className: "ck-empty" }, props.t.empty);
    return h("div", { className: "ck-table-wrap" }, h("table", { className: "ck-table ck-matrix" },
      h("thead", null, h("tr", null, h("th", null, text(d.row_label || "")), cols.map(function (c) { return h("th", { key: c }, c); }))),
      h("tbody", null, d.rows.map(function (r, i) {
        var cells = Array.isArray(r.cells) ? r.cells : cols.map(function (c) { return (r.cells || {})[c]; });
        return h("tr", { key: i },
          h("th", { scope: "row", className: "ck-row-label" }, r.href ? h(Link, { href: r.href }, text(r.label)) : text(r.label)),
          cols.map(function (c, j) { return h("td", { key: c, "data-label": c }, h(Cell, { cell: cells[j], mono: true })); }));
      }))));
  }

  function ListView(props) {
    var items = props.data.items || [];
    if (!items.length) return h("div", { className: "ck-empty" }, props.t.empty);
    return h("ul", { className: "ck-list" }, items.map(function (it, i) {
      return h("li", { key: i },
        it.status ? h("span", { className: statusClass(it.status) }) : null,
        h("div", { className: "ck-li-main" },
          h("div", null, it.href ? h(Link, { href: it.href }, text(it.title)) : text(it.title)),
          it.text ? h("div", { className: "ck-sub" }, text(it.text)) : null),
        it.meta ? h("span", { className: "ck-li-meta" }, text(it.meta)) : null);
    }));
  }

  function KpiView(props) {
    var items = props.data.items || [];
    if (!items.length) return h("div", { className: "ck-empty" }, props.t.empty);
    return h("div", { className: "ck-kpis" }, items.map(function (it, i) {
      return h("span", { key: i },
        it.status ? h("span", { className: statusClass(it.status) }) : null,
        h("b", null, text(it.value), it.unit ? " " + text(it.unit) : ""), text(it.label),
        it.hint ? h("span", { className: "ck-kpi-hint" }, text(it.hint)) : null);
    }));
  }

  function StepsView(props) {
    var d = props.data;
    var groups = Array.isArray(d.groups) ? d.groups : [{ label: "", steps: d.steps || [], footer: d.footer }];
    if (!groups.length) return h("div", { className: "ck-empty" }, props.t.empty);
    return h("div", null, groups.map(function (g, gi) {
      var steps = g.steps || [];
      return h("div", { className: "ck-group", key: gi },
        g.label || g.version ? h("div", { className: "ck-group-head" },
          g.status ? h("span", { className: statusClass(g.status) }) : null,
          h("b", null, g.href ? h(Link, { href: g.href }, text(g.label)) : text(g.label)),
          g.version ? h("span", { className: "ck-ver" }, text(g.version)) : null,
          g.meta ? h("span", { className: "ck-muted" }, text(g.meta)) : null) : null,
        h("div", { className: "ck-steps", style: { gridTemplateColumns: "repeat(" + Math.max(1, steps.length) + ", minmax(0, 1fr))" } },
          steps.map(function (s, si) {
            var st = typeof s === "object" ? s : { label: s, state: "todo" };
            return h("div", { key: si, className: "ck-step ck-st-" + (STEP_STATES[st.state] ? st.state : "todo") },
              text(st.label), st.note ? h("span", { className: "ck-note" }, text(st.note)) : null);
          })),
        g.footer ? h("div", { className: "ck-foot" }, h("span", null, text(g.footer))) : null);
    }));
  }

  var DATA_VIEWS = { table: TableView, matrix: MatrixView, list: ListView, kpi: KpiView, steps: StepsView };

  // ---- module frame ---------------------------------------------------------------------

  function moduleMeta(module, payload, t) {
    var none = { text: "", title: undefined };
    if (!payload) return none;
    if (module.core === "inbox" && payload.data) return none;
    if (module.core === "agents" && payload.data) return { text: t.board + " " + payload.data.board };
    var d = payload.data || {};
    var parts = [], titles = [];
    if (d.meta) { parts.push(text(d.meta)); titles.push(text(d.meta)); }
    var sources = Array.isArray(d.sources) ? d.sources.map(text) : [];
    if (sources.length === 1) parts.push(sources[0]);
    else if (sources.length > 1) parts.push(sources.length + " " + t.sources);
    titles = titles.concat(sources);
    var when = d.updated_at || payload.updated_at;
    if (when && module.kind === "data") parts.push(clock(when));
    return { text: parts.join(" · "), title: titles.length ? titles.join("\n") : undefined };
  }

  function Skeleton(props) {
    var rows = [];
    for (var i = 0; i < (props.rows || 2); i++) rows.push(h("span", { key: i, className: "ck-bone", style: { width: (92 - i * 17) + "%" } }));
    return h("div", { className: "ck-skeleton", role: "status", "aria-busy": "true" },
      h("span", { className: "ck-sr" }, props.t.loading), rows);
  }

  function ModuleFrame(props) {
    var module = props.module, payload = props.payload, t = props.t;
    var body;
    if (module.kind === "invalid") {
      body = h("div", { className: "ck-error" }, t.moduleError + ": ", h("code", null, text(module.error)));
    } else if (!payload) {
      body = h(Skeleton, { t: t, rows: module.kind === "data" ? 3 : 2 });
    } else if (!payload.data) {
      body = h("div", { className: "ck-error" }, t.moduleError + ": ", h("code", null, text(payload.error)));
    } else {
      var content = props.render(payload.data);
      body = h(React.Fragment, null,
        payload.stale ? h("div", { className: "ck-stale" }, t.staleData + " " + text(payload.error)) : null,
        h(Boundary, { label: t.renderError }, content));
    }
    var title = (payload && payload.data && payload.data.title && module.kind === "data") ? payload.data.title : module.title;
    var openCount = module.core === "inbox" && payload && payload.data ? payload.data.open_count : null;
    var meta = moduleMeta(module, payload, t);
    return h("section", { className: "ck-mod", "data-module": module.id, "aria-busy": props.busy ? "true" : undefined },
      h("header", null, h("h2", null, text(title)),
        openCount !== null ? h("span", { className: cls("ck-badge", openCount > 0 && "ck-hot") }, openCount + " " + t.open) : null,
        h("span", { className: "ck-meta", title: meta.title || meta.text || undefined }, meta.text),
        props.busy || (payload && payload.refreshing)
          ? h("span", { className: "ck-spin", role: "status", "aria-label": t.loading, title: t.loading }) : null),
      body);
  }

  // ---- question panel -------------------------------------------------------------------

  function QuestionPanel(props) {
    var t = props.t, qid = props.qid;
    var st = useState(null), detail = st[0], setDetail = st[1];
    var er = useState(null), error = er[0], setError = er[1];
    var draft = props.draft || {};
    var reply = draft.text || "";
    var ready = !!(draft.option || reply.trim());
    var load = useCallback(function () {
      setError(null);
      call("/questions/" + encodeURIComponent(qid)).then(setDetail, function (e) { setError(text(e && e.message || e)); });
    }, [qid]);
    useEffect(load, [load, props.version]);
    useEffect(function () {
      function onKey(e) { if (e.key === "Escape") props.onClose(); }
      window.addEventListener("keydown", onKey);
      return function () { window.removeEventListener("keydown", onKey); };
    }, []);
    var q = detail && detail.question, ex = detail && detail.excerpt;
    var open = q && q.status === "open";
    var busy = props.busy === qid || props.busy === "*";
    var canRedeliver = q && q.answer && q.answer.delivery && /^(failed|client_pending|copied|drafted|partial)$/.test(q.answer.delivery.status);
    return h(React.Fragment, null,
      h("div", { className: "ck-drawer-backdrop", onClick: props.onClose }),
      h("aside", { className: "ck-drawer", role: "dialog", "aria-label": qid },
        h("header", null,
          h("span", { className: "ck-mono ck-muted" }, qid),
          h("h2", null, q ? q.title : t.loading),
          h("button", { type: "button", className: "ck-ghost", onClick: props.onClose }, t.close)),
        h("div", { className: "ck-body" },
          error ? h("div", { className: "ck-error" }, h("code", null, error)) : null,
          q ? h(React.Fragment, null,
            h("div", { className: "ck-kv" },
              h("span", null, t.status), h("span", null, q.status + (q.asked_at ? " · " + age(q.asked_at, t) : "")),
              q.topic ? h("span", null, t.topic) : null, q.topic ? h("span", null, q.topic) : null,
              h("span", null, t.source), h("span", null, sourceLabel(q.source, t),
                q.source && q.source.session_id ? h("span", { className: "ck-mono ck-muted" }, " " + q.source.session_id) : null)),
            q.context_md ? h("div", { className: "ck-section" }, h("h4", null, t.context), h(Markdown, { source: q.context_md })) : null,
            (q.options || []).length ? h("div", { className: "ck-section" }, h("h4", null, t.options),
              q.options.map(function (o) {
                var picked = draft.option === o.key;
                return h("div", { key: o.key, className: cls("ck-option-card", o.recommended && "ck-rec", picked && "ck-picked") },
                  h("div", { className: "ck-opt-title" }, o.key + " · " + o.label,
                    o.recommended ? h("span", { className: "ck-rec-tag" }, t.recommended) : null),
                  open ? h("button", { type: "button", className: "ck-ghost", disabled: busy, "aria-pressed": picked ? "true" : "false",
                    onClick: function () { props.onDraft(q, { option: picked ? null : o.key }); } }, picked ? t.picked : t.choose) : h("span"),
                  o.consequence ? h("div", { className: "ck-cons" }, o.consequence) : null);
              })) : null,
            (q.links || []).length ? h("div", { className: "ck-section" }, h("h4", null, t.links),
              h("ul", { className: "ck-md" }, q.links.map(function (l, i) { return h("li", { key: i }, h(Link, { href: l.url }, l.label)); }))) : null,
            ex ? h("div", { className: "ck-section" },
              h("h4", null, ex.kind === "kanban" ? t.comments + (ex.task ? " · " + ex.task.id + " (" + ex.task.status + ")" : "") : t.history),
              ex.error ? h("div", { className: "ck-delivery ck-warn" }, text(ex.error)) : null,
              (ex.messages || []).length ? h("div", { className: "ck-msgs" }, ex.messages.map(function (m, i) {
                var who = m.role === "user" ? t.user : m.role === "assistant" ? ((q.source && q.source.agent) || t.assistant) : text(m.author);
                return h("div", { key: i, className: cls("ck-msg", m.role === "user" && "ck-user") },
                  h("span", { className: "ck-who" }, who + " · " + clock(m.ts)), text(m.text));
              })) : (!ex.error && ex.kind !== "none" ? h("div", { className: "ck-muted" }, t.noHistory) : null)) : null,
            open ? h("div", { className: "ck-section" }, h("h4", null, t.answer),
              h("div", { className: "ck-reply" },
                h("textarea", { value: reply, placeholder: t.replyTo + " " + ((q.source && q.source.agent) || "Agent") + " …",
                  onChange: function (e) { props.onDraft(q, { text: e.target.value }); } }),
                h("button", { type: "button", className: "ck-send", disabled: busy || !ready,
                  onClick: function () { props.onAnswer(q, { option: draft.option, text: reply.trim() }); } }, busy ? t.sending : t.sendNow)),
              h("div", { className: "ck-hint" }, t.draftHint)) : null,
            q.answer ? h("div", { className: "ck-section" }, h("h4", null, t.answered),
              h("div", null, q.answer.option ? q.answer.option + " – " + text(q.answer.option_label) : null),
              q.answer.text ? h("div", { className: "ck-md" }, h("p", null, q.answer.text)) : null,
              h("div", { className: cls("ck-delivery", deliveryTone(q.answer)) }, deliveryLabel(q.answer, t),
                q.answer.delivery && q.answer.delivery.detail ? " · " + q.answer.delivery.detail : ""),
              canRedeliver ? h("div", { style: { marginTop: 8 } }, h("button", { type: "button", className: "ck-ghost", disabled: busy,
                onClick: function () { props.onRedeliver(q); } }, t.redeliver)) : null) : null) : null)));
  }

  // ---- data loading ---------------------------------------------------------------------

  // Layout comes from /config right away; every module then loads on its own, so a slow data module
  // never holds back the inbox. Modules still refreshing server-side are polled until they settle.
  function useCockpitData() {
    var cf = useState({ config: null, error: null, at: null }), conf = cf[0], setConf = cf[1];
    var md = useState({}), modules = md[0], setModules = md[1];
    var bz = useState({}), busy = bz[0], setBusy = bz[1];
    var gen = useRef(0), alive = useRef(true), polls = useRef({}), timer = useRef(null), configRef = useRef(null);

    var loadModule = useCallback(function (m, force, attempt) {
      if (m.kind === "invalid") return Promise.resolve();
      var g = gen.current;
      clearTimeout(polls.current[m.id]);
      setBusy(function (b) { var next = Object.assign({}, b); next[m.id] = true; return next; });
      return call("/modules/" + encodeURIComponent(m.id) + (force ? "?force=true" : "")).then(function (payload) {
        if (!alive.current || g !== gen.current) return;
        setModules(function (all) { var next = Object.assign({}, all); next[m.id] = payload; return next; });
        if (payload && payload.refreshing && (attempt || 0) < 40) {
          polls.current[m.id] = setTimeout(function () { loadModule(m, false, (attempt || 0) + 1); }, 2500);
        }
      }, function (e) {
        if (!alive.current || g !== gen.current) return;
        setModules(function (all) {
          var next = Object.assign({}, all);
          next[m.id] = all[m.id] && all[m.id].data ? Object.assign({}, all[m.id], { stale: true, error: text(e && e.message || e) })
            : { ok: false, data: null, error: text(e && e.message || e) };
          return next;
        });
      }).then(function () {
        if (!alive.current || g !== gen.current) return;
        setBusy(function (b) { var next = Object.assign({}, b); delete next[m.id]; return next; });
      });
    }, []);

    var load = useCallback(function (force, reset) {
      if (reset) {
        gen.current += 1;
        Object.keys(polls.current).forEach(function (id) { clearTimeout(polls.current[id]); });
        setModules({});
        setBusy({});
      }
      var g = gen.current;
      return call("/config").then(function (config) {
        if (!alive.current || g !== gen.current) return;
        configRef.current = config;
        setConf({ config: config, error: null, at: Date.now() });
        return Promise.all((config.modules || []).map(function (m) { return loadModule(m, force); }));
      }, function (e) {
        if (alive.current && g === gen.current) setConf(function (c) { return Object.assign({}, c, { error: text(e && e.message || e), at: c.at }); });
      });
    }, [loadModule]);

    var reloadCore = useCallback(function () {
      var config = configRef.current;
      if (!config) return load(false);
      return Promise.all((config.modules || []).filter(function (m) { return m.kind === "core"; })
        .map(function (m) { return loadModule(m, false); }));
    }, [load, loadModule]);

    useEffect(function () {
      alive.current = true;
      load(false);
      return function () {
        alive.current = false;
        clearTimeout(timer.current);
        Object.keys(polls.current).forEach(function (id) { clearTimeout(polls.current[id]); });
      };
    }, [load]);

    var refreshSeconds = conf.config ? Math.max(15, Number(conf.config.refresh) || 120) : 120;
    useEffect(function () {
      clearTimeout(timer.current);
      timer.current = setTimeout(function tick() {
        if (typeof document !== "undefined" && document.hidden) { timer.current = setTimeout(tick, 5000); return; }
        load(false);
      }, refreshSeconds * 1000);
      return function () { clearTimeout(timer.current); };
    }, [conf.at, refreshSeconds, load]);

    return { config: conf.config, error: conf.error, at: conf.at, modules: modules, busy: busy,
      load: load, reloadCore: reloadCore, refreshSeconds: refreshSeconds };
  }

  function deliverClientSide(delivery, t) {
    var client = delivery.client;
    var chain = env.deliverChat ? env.deliverChat(client) : Promise.resolve(null);
    return chain.then(function (result) {
      if (result && result.status && result.status !== "failed") return result;
      var prior = result && result.detail ? result.detail + "; " : "";
      if (!env.copyText) return { status: "failed", detail: prior + "no client delivery available" };
      return env.copyText(client.text).then(function (ok) {
        return ok ? { status: "copied", detail: prior + "clipboard" } : { status: "failed", detail: prior + "clipboard unavailable" };
      });
    }).then(function (result) {
      result.mode = client.mode;
      return result;
    });
  }

  // ---- app ------------------------------------------------------------------------------

  function App() {
    var ov = useCockpitData();
    var fl = useState(""), filter = fl[0], setFilter = fl[1];
    var sel = useState(null), selected = sel[0], setSelected = sel[1];
    var bz = useState(null), busy = bz[0], setBusy = bz[1];
    var ts = useState(null), toast = ts[0], setToast = ts[1];
    var vs = useState(0), version = vs[0], setVersion = vs[1];
    var fr = useState(false), forcing = fr[0], setForcing = fr[1];
    var ag = useState({ list: [], current: null }), agents = ag[0], setAgents = ag[1];
    var config = ov.config, modules = ov.modules;
    var t = useT(config && config.language);

    var sr = useState({ list: [], current: null }), sources = sr[0], setSources = sr[1];

    var loadAgents = useCallback(function (resetStored) {
      return env.api("/agents").then(function (res) {
        var list = (res && res.agents) || [];
        var saved = resetStored ? null : storedAgent();
        var pick = saved && list.indexOf(saved) >= 0 ? saved : res.default;
        setAgents({ list: list, current: pick });
        if (pick !== currentAgent) {
          var first = currentAgent === null;
          currentAgent = pick;
          if (!first || pick !== res.default) ov.load(false, true);
        }
      }, function () {});
    }, [ov.load]);

    useEffect(function () {
      if (env.sources) env.sources().then(setSources, function () {});
      loadAgents(false);
    }, []);

    var switchSource = useCallback(function (id) {
      env.selectSource(id);
      setSources(function (s) { return Object.assign({}, s, { current: id }); });
      currentAgent = null;
      setSelected(null);
      setFilter("");
      loadAgents(true).then(function () { ov.load(false, true); });
    }, [loadAgents, ov.load]);

    var switchAgent = useCallback(function (name) {
      currentAgent = name;
      storeAgent(name);
      setAgents(function (a) { return Object.assign({}, a, { current: name }); });
      setSelected(null);
      setFilter("");
      ov.load(false, true);
    }, [ov.load]);

    useEffect(function () {
      if (!toast) return undefined;
      var id = setTimeout(function () { setToast(null); }, toast.bad ? 7000 : 3500);
      return function () { clearTimeout(id); };
    }, [toast]);

    var showDelivery = useCallback(function (q, delivery) {
      var label = t.delivery[delivery.status === "client" ? "client_pending" : delivery.status] || delivery.status;
      setToast({ text: q.id + ": " + label + (delivery.detail && delivery.status === "failed" ? " – " + delivery.detail : ""),
        bad: delivery.status === "failed" });
    }, [t]);

    var finishClient = useCallback(function (ids, delivery) {
      if (delivery.status !== "client") return Promise.resolve(delivery);
      return deliverClientSide(delivery, t).then(function (result) {
        return Promise.all(ids.map(function (id) {
          return call("/questions/" + encodeURIComponent(id) + "/delivery", { method: "POST", body: result });
        })).then(function () { return result; });
      });
    }, [t]);

    var draftKey = agents.current || (config && config.profile) || "default";
    var dr = useState(function () { return loadDrafts(draftKey); }), drafts = dr[0], setDrafts = dr[1];
    var draftKeyRef = useRef(draftKey);
    useEffect(function () {
      if (draftKeyRef.current === draftKey) return;
      draftKeyRef.current = draftKey;
      setDrafts(loadDrafts(draftKey));
    }, [draftKey]);
    var updateDrafts = useCallback(function (fn) {
      setDrafts(function (prev) {
        var next = fn(Object.assign({}, prev));
        saveDrafts(draftKeyRef.current, next);
        return next;
      });
    }, []);
    var onDraft = useCallback(function (q, patch) {
      updateDrafts(function (next) {
        var d = Object.assign({}, next[q.id] || {}, patch);
        if (!d.option && !d.text) delete next[q.id]; else next[q.id] = d;
        return next;
      });
    }, [updateDrafts]);
    var dropDrafts = useCallback(function (ids) {
      updateDrafts(function (next) { ids.forEach(function (id) { delete next[id]; }); return next; });
    }, [updateDrafts]);

    var inboxPayload = ((config && config.modules) || []).filter(function (m) { return m.core === "inbox"; })
      .map(function (m) { return modules[m.id]; })[0];
    var openIds = inboxPayload && inboxPayload.data ? (inboxPayload.data.open || []).map(function (q) { return q.id; }) : null;
    useEffect(function () {
      if (!openIds) return;
      var stale = Object.keys(drafts).filter(function (id) { return openIds.indexOf(id) < 0; });
      if (stale.length) dropDrafts(stale);
    }, [openIds && openIds.join(","), drafts, dropDrafts]);
    var pending = Object.keys(drafts).filter(function (id) { return draftReady(drafts[id]) && (!openIds || openIds.indexOf(id) >= 0); });

    var sendAll = useCallback(function () {
      var ids = pending.slice();
      if (!ids.length) return;
      setBusy("*");
      var body = { answers: ids.map(function (id) {
        return { id: id, option: drafts[id].option || null, text: (drafts[id].text || "").trim() };
      }) };
      call("/answers", { method: "POST", body: body })
        .then(function (res) {
          var failed = (res.results || []).filter(function (r) { return !r.ok; });
          dropDrafts((res.results || []).filter(function (r) { return r.ok || !/needs an option|has no option/.test(r.error || ""); })
            .map(function (r) { return r.id; }));
          return Promise.all((res.deliveries || []).map(function (g) {
            return finishClient(g.ids, g.delivery).then(function (d) { return { ids: g.ids, delivery: d }; });
          })).then(function (outcomes) {
            var parts = outcomes.map(function (o) {
              var s = o.delivery.status === "client" ? "client_pending" : o.delivery.status;
              return o.ids.join(", ") + ": " + (t.delivery[s] || s);
            }).concat(failed.map(function (r) { return r.id + ": " + r.error; }));
            var bad = failed.length > 0 || outcomes.some(function (o) { return o.delivery.status === "failed"; });
            setToast({ text: parts.join(" · "), bad: bad });
          });
        })
        .catch(function (e) { setToast({ text: text(e && e.message || e), bad: true }); })
        .then(function () { setBusy(null); setVersion(function (v) { return v + 1; }); ov.reloadCore(); });
    }, [pending.join(","), drafts, finishClient, dropDrafts, t, ov.reloadCore]);

    var onAnswer = useCallback(function (q, payload) {
      setBusy(q.id);
      call("/answer", { method: "POST", body: { id: q.id, option: payload.option || null, text: payload.text || "" } })
        .then(function (res) {
          dropDrafts([q.id]);
          return finishClient([res.question.id], res.delivery).then(function (d) { showDelivery(res.question, d); });
        })
        .catch(function (e) { setToast({ text: q.id + ": " + text(e && e.message || e), bad: true }); })
        .then(function () { setBusy(null); setVersion(function (v) { return v + 1; }); ov.reloadCore(); });
    }, [finishClient, showDelivery, dropDrafts, ov.reloadCore]);

    var onRedeliver = useCallback(function (q) {
      setBusy(q.id);
      call("/answer", { method: "POST", body: { id: q.id, redeliver: true } })
        .then(function (res) { return finishClient([res.question.id], res.delivery).then(function (d) { showDelivery(res.question, d); }); })
        .catch(function (e) { setToast({ text: q.id + ": " + text(e && e.message || e), bad: true }); })
        .then(function () { setBusy(null); setVersion(function (v) { return v + 1; }); ov.reloadCore(); });
    }, [finishClient, showDelivery, ov.reloadCore]);

    var onTodo = useCallback(function (id, state) {
      call("/todo/" + encodeURIComponent(id), { method: "POST", body: { state: state } })
        .catch(function (e) { setToast({ text: text(e && e.message || e), bad: true }); })
        .then(function () { ov.reloadCore(); });
    }, [ov.reloadCore]);

    var chips = useMemo(function () {
      var counts = {}, titles = {}, order = [];
      ((config && config.modules) || []).forEach(function (m) {
        var d = modules[m.id] && modules[m.id].data;
        if (!d) return;
        if (m.core === "topics" && Array.isArray(d.topics)) {
          d.topics.forEach(function (tp) { if (!(tp.id in titles)) { titles[tp.id] = tp.title; order.push(tp.id); } });
        }
        if (m.core === "inbox" && Array.isArray(d.open)) {
          d.open.forEach(function (q) {
            if (!q.topic) return;
            counts[q.topic] = (counts[q.topic] || 0) + 1;
            if (!(q.topic in titles)) { titles[q.topic] = q.topic_title || q.topic; order.push(q.topic); }
          });
        }
      });
      return order.map(function (id) { return { id: id, title: titles[id], count: counts[id] || 0 }; });
    }, [config, modules]);

    function renderModule(m) {
      var payload = modules[m.id];
      var render = function (d) {
        if (m.core === "inbox") return h(InboxView, { data: d, t: t, filter: filter, busy: busy, drafts: drafts, onOpen: setSelected, onAnswer: onAnswer, onDraft: onDraft });
        if (m.core === "topics") return h(TopicsView, { data: d, t: t, filter: filter });
        if (m.core === "todo") return h(TodoView, { data: d, t: t, filter: filter, onTodo: onTodo });
        if (m.core === "agents") return h(AgentsView, { data: d, t: t });
        if (m.core === "score") return h(ScoreView, { data: d, t: t });
        var View = DATA_VIEWS[m.view];
        return View ? h(View, { data: d, t: t }) : h("div", { className: "ck-error" }, "unknown view " + text(m.view));
      };
      return h(ModuleFrame, { key: m.id, module: m, payload: payload, t: t, render: render, busy: !!ov.busy[m.id] && !!payload });
    }

    var style = config && config.ui && config.ui.accent ? { "--ck-accent": config.ui.accent, "--ck-accent-config": config.ui.accent } : undefined;
    if (!config) {
      return h("div", { className: "ck-root", style: style },
        ov.error ? h("div", { className: "ck-error" }, t.moduleError + ": " + ov.error)
          : h("div", { className: "ck-main" },
              h("div", { className: "ck-col" }, h("section", { className: "ck-mod" }, h(Skeleton, { t: t, rows: 4 }))),
              h("div", { className: "ck-col" }, h("section", { className: "ck-mod" }, h(Skeleton, { t: t, rows: 3 })))));
    }
    var left = config.modules.filter(function (m) { return m.column === "left"; });
    var right = config.modules.filter(function (m) { return m.column !== "left"; });
    var nextIn = ov.at ? Math.max(0, Math.round((ov.at + ov.refreshSeconds * 1000 - Date.now()) / 60000)) : null;
    return h("div", { className: "ck-root", style: style },
      h("div", { className: "ck-top" },
        h("div", { className: "ck-brand" }, "Cockpit", agents.list.length > 1 ? null :
          h("small", null, [config.instance, config.agent].filter(Boolean).join(" · "))),
        sources.list.length > 1 ? h("select", { className: "ck-agent", "aria-label": t.source, value: sources.current || "",
          onChange: function (e) { switchSource(e.target.value); } },
          sources.list.map(function (s) { return h("option", { key: s.id, value: s.id }, s.label); })) : null,
        agents.list.length > 1 ? h("select", { className: "ck-agent", "aria-label": t.agent, value: agents.current || config.profile || "",
          onChange: function (e) { switchAgent(e.target.value); } },
          agents.list.map(function (name) { return h("option", { key: name, value: name }, name); })) : null,
        chips.length ? h("div", { className: "ck-chips", role: "group" },
          h("button", { type: "button", className: "ck-chip", "aria-pressed": filter === "" ? "true" : "false", onClick: function () { setFilter(""); } }, t.all),
          chips.map(function (c) {
            return h("button", { key: c.id, type: "button", className: "ck-chip", "aria-pressed": filter === c.id ? "true" : "false",
              onClick: function () { setFilter(filter === c.id ? "" : c.id); } }, c.title, c.count ? h("span", { className: "ck-n" }, c.count) : null);
          })) : null,
        h("div", { className: "ck-spacer" }),
        h("span", { className: "ck-status-line" },
          ov.error ? h("span", { className: "ck-delivery ck-bad" }, ov.error + " · ") : null,
          t.updated + " " + clock(ov.at / 1000) + (nextIn !== null ? " · " + t.next + " " + nextIn + " " + t.minutes : "")),
        h("button", { type: "button", className: "ck-ghost", disabled: forcing, "aria-busy": forcing ? "true" : undefined,
          onClick: function () {
            setForcing(true);
            ov.load(true).then(function () { setForcing(false); }, function () { setForcing(false); });
          } }, forcing ? h("span", { className: "ck-spin ck-spin-inline", "aria-hidden": "true" }) : null, t.refresh)),
      (config.errors || []).length ? h("div", { className: "ck-banner" }, t.configErrors + " " + config.errors.join(" · ")) : null,
      h("div", { className: "ck-main" },
        h("div", { className: "ck-col" }, left.map(renderModule)),
        h("div", { className: "ck-col" }, right.map(renderModule))),
      pending.length ? h("div", { className: "ck-batch", role: "region", "aria-label": t.sendAll },
        h("span", { className: "ck-batch-count" }, pending.length + " " + (pending.length === 1 ? t.draftedOne : t.draftedMany)),
        h("div", { className: "ck-spacer" }),
        h("button", { type: "button", className: "ck-ghost", disabled: busy === "*",
          onClick: function () { dropDrafts(pending); } }, t.discard),
        h("button", { type: "button", className: "ck-send", disabled: busy === "*", onClick: sendAll },
          busy === "*" ? t.sending : t.sendAll)) : null,
      selected ? h(QuestionPanel, { qid: selected, t: t, busy: busy, version: version, draft: drafts[selected],
        onClose: function () { setSelected(null); }, onAnswer: onAnswer, onDraft: onDraft, onRedeliver: onRedeliver }) : null,
      toast ? h("div", { className: cls("ck-toast", toast.bad && "ck-bad"), role: "status" }, toast.text) : null);
  }

  function OpenCount(props) {
    var st = useState(null), summary = st[0], setSummary = st[1];
    useEffect(function () {
      var alive = true, id = null;
      function tick() {
        env.api("/summary").then(function (s) { if (alive) setSummary(s); }, function () {}).then(function () {
          if (alive) id = setTimeout(tick, 60000);
        });
      }
      tick();
      return function () { alive = false; if (id) clearTimeout(id); };
    }, []);
    if (!summary || !summary.open) return null;
    return h("button", { type: "button", className: "ck-statuschip", onClick: props.onClick, title: "Cockpit" },
      h("span", { className: "ck-dot" }), summary.open + (summary.language === "en" ? " open" : " offen"));
  }

  return { App: App, OpenCount: OpenCount, Markdown: Markdown };
}
