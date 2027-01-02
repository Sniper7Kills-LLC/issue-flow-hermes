// issue-flow-projects: dashboard tab for the issue-flow projects registry.
// A hand-written IIFE on window.__HERMES_PLUGIN_SDK__; no build step, no dependency, no external
// resource. The backend is plugin_api.py, mounted at /api/plugins/issue-flow-projects/.
(function () {
  "use strict";

  var SDK = window.__HERMES_PLUGIN_SDK__;
  var React = SDK.React;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback;
  var C = SDK.components;
  var h = React.createElement;
  var API = "/api/plugins/issue-flow-projects";
  var NAME = /^[a-z0-9][a-z0-9-]{0,40}$/;
  var CHANNEL = /^[0-9]{17,20}$/;
  var RESTART = "Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: " +
    "this page still runs the old version.";
  var RESTART_DUE = "Restart the gateway of this machine: a plugin of issue-flow still runs the old version.";

  function request(path, method, body) {
    var init = { method: method || "GET" };
    if (body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    return SDK.fetchJSON(API + path, init);
  }

  // fetchJSON throws Error("<status>: <body>"); the backend body is {"detail": "<one line>"}.
  function messageOf(error) {
    var text = String((error && error.message) || error);
    var cut = text.replace(/^\d+:\s*/, "");
    try {
      var parsed = JSON.parse(cut);
      if (parsed && typeof parsed.detail === "string") return parsed.detail;
    } catch (ignored) { /* not JSON */ }
    return cut;
  }

  function text(value) {
    return value === null || value === undefined || value === "" ? "-" : String(value);
  }

  // A copy without a prototype: a name from outside, such as `constructor`, finds no inherited member (contract 12.102).
  function named(values) {
    return Object.assign(Object.create(null), values);
  }

  function Field(props) {
    return h("div", { className: "ifp-field" },
      h(C.Label, { htmlFor: props.id }, props.label),
      h(C.Input, {
        id: props.id, value: props.value, placeholder: props.placeholder || "",
        onChange: function (event) { props.onChange(event.target.value); },
      }),
      props.hint ? h("span", { className: "text-xs text-muted-foreground" }, props.hint) : null);
  }

  function AddForm(props) {
    var s = useState({ client: "", slug: "", mode: "path", path: "", clone: "", dest: "", channel: "" });
    var form = s[0], setForm = s[1];
    var b = useState(false), busy = b[0], setBusy = b[1];
    var e = useState(""), error = e[0], setError = e[1];

    function set(key) {
      return function (value) {
        setForm(function (old) { var next = Object.assign({}, old); next[key] = value; return next; });
      };
    }

    function submit() {
      var problem = !NAME.test(form.client) ? "Client: lowercase letters, digits and -, at most 41 characters."
        : !NAME.test(form.slug) ? "Slug: lowercase letters, digits and -, at most 41 characters."
        : form.mode === "path" && !form.path.trim() ? "Give the path of an existing clone."
        : form.mode === "clone" && !form.clone.trim() ? "Give the clone URL."
        : form.channel.trim() && !CHANNEL.test(form.channel.trim()) ? "Discord channel id: 17 to 20 digits."
        : "";
      if (problem) { setError(problem); return; }
      var body = { client: form.client, slug: form.slug };
      if (form.mode === "path") body.path = form.path.trim();
      else { body.clone = form.clone.trim(); if (form.dest.trim()) body.dest = form.dest.trim(); }
      if (form.channel.trim()) body.discordChannel = form.channel.trim();
      setBusy(true);
      setError("");
      props.onSend();
      request("/projects", "POST", body).then(function (out) {
        setBusy(false);
        props.onAdded(body.slug, out);
      }).catch(function (err) {
        setBusy(false);
        setError(messageOf(err));
      });
    }

    return h(C.Card, null,
      h(C.CardHeader, null, h(C.CardTitle, null, "Add project")),
      h(C.CardContent, null,
        h("div", { className: "ifp-root" },
          h("div", { className: "ifp-form" },
            h(Field, { id: "ifp-client", label: "Client", value: form.client, onChange: set("client"),
                       placeholder: "acme", hint: "The client's category in Discord." }),
            h(Field, { id: "ifp-slug", label: "Project slug", value: form.slug, onChange: set("slug"),
                       placeholder: "widgets", hint: "Board name: if-<slug>." }),
            h(Field, { id: "ifp-channel", label: "Discord channel id (optional)", value: form.channel,
                       onChange: set("channel"), placeholder: "123456789012345678" })),
          h("div", { className: "ifp-row" },
            h(C.Button, { type: "button", disabled: form.mode === "path",
                          onClick: function () { set("mode")("path"); } }, "Existing clone"),
            h(C.Button, { type: "button", disabled: form.mode === "clone",
                          onClick: function () { set("mode")("clone"); } }, "Clone a URL")),
          form.mode === "path"
            ? h(Field, { id: "ifp-path", label: "Path of the clone", value: form.path, onChange: set("path"),
                         placeholder: "/home/me/src/acme/widgets",
                         hint: "A git repository with a remote named origin." })
            : h("div", { className: "ifp-form" },
                h(Field, { id: "ifp-clone", label: "Clone URL", value: form.clone, onChange: set("clone"),
                           placeholder: "git@github.com:acme/widgets.git" }),
                h(Field, { id: "ifp-dest", label: "Destination (optional)", value: form.dest,
                           onChange: set("dest"), hint: "Default: ~/src/<client>/<slug>." })),
          error ? h("div", { className: "ifp-error", role: "alert" }, error) : null,
          busy ? h("div", { className: "text-sm text-muted-foreground" },
                   "Working. Cloning and creating the board can take a minute.") : null,
          h("div", { className: "ifp-row" },
            h(C.Button, { type: "button", disabled: busy, onClick: submit }, "Add project"),
            h(C.Button, { type: "button", disabled: busy, onClick: props.onCancel }, "Cancel")))));
  }

  // The id of the machine that owns the project, or null when this machine does.
  function otherOwner(project) {
    return project.owner && project.owner !== "local" ? project.owner : null;
  }

  function CardCounts(props) {
    // The board of a project on another machine is not read here.
    if (props.owner) return h("span", { className: "text-muted-foreground" }, "on " + props.owner);
    if (props.cards === null || props.cards === undefined) {
      return h("span", { className: "text-muted-foreground" }, "unavailable");
    }
    var cards = named(props.cards);
    var names = Object.keys(cards).sort();
    if (!names.length) return h("span", { className: "text-muted-foreground" }, "no cards");
    return h("div", { className: "ifp-badges" }, names.map(function (name) {
      return h(C.Badge, { key: name }, name + " " + cards[name]);
    }));
  }

  function UsagePanel(props) {
    var report = props.report;
    var total = report.total || {};
    var byRole = named(report.byRole);
    var roles = Object.keys(byRole).sort();
    function money(value) { return "$" + Number(value || 0).toFixed(2); }
    return h("div", { className: "ifp-panel" },
      h("div", { className: "ifp-row" },
        h("strong", null, "Usage of " + props.slug + " (board " + text(report.board) + ")"),
        h(C.Button, { type: "button", onClick: props.onClose }, "Close")),
      h("p", { className: "text-sm" },
        total.runs + " runs, " + total.requests + " requests, " + total.inputTokens + " input and " +
        total.outputTokens + " output tokens, estimated cost " + money(total.costUsd) +
        (total.missing ? " (" + total.missing + " runs without data)" : "") + "."),
      roles.length ? h("table", { className: "ifp-table" },
        h("thead", null, h("tr", null,
          ["Role", "Runs", "Requests", "Input", "Output", "Cost"].map(function (name) {
            return h("th", { key: name }, name);
          }))),
        h("tbody", null, roles.map(function (role) {
          var row = byRole[role];
          return h("tr", { key: role },
            h("td", null, role), h("td", null, row.runs), h("td", null, row.requests),
            h("td", null, row.inputTokens), h("td", null, row.outputTokens), h("td", null, money(row.costUsd)));
        }))) : h("p", { className: "text-sm text-muted-foreground" }, "No runs recorded yet."));
  }

  function ProjectRow(props) {
    var p = props.project;
    var m = useState(""), mode = m[0], setMode = m[1];            // "", "channel", "remove"
    var c = useState(""), channel = c[0], setChannel = c[1];
    var a = useState(false), archive = a[0], setArchive = a[1];
    var bz = useState(false), busy = bz[0], setBusy = bz[1];
    var er = useState(""), error = er[0], setError = er[1];
    var u = useState(null), usage = u[0], setUsage = u[1];
    var forge = p.forge || {};
    var owner = otherOwner(p);
    // The warnings of the last change of the channel, until the next action of this row (contract 12.174).
    var w = useState([]), warnings = w[0], setWarnings = w[1];

    function done() { setBusy(false); setMode(""); setError(""); props.onChanged(); }
    function failed(err) { setBusy(false); setError(messageOf(err)); }

    function saveChannel() {
      var value = channel.trim();
      if (value && !CHANNEL.test(value)) { setError("Discord channel id: 17 to 20 digits, or empty to unbind."); return; }
      setBusy(true);
      setError("");
      request("/projects/" + encodeURIComponent(p.slug), "PATCH", { discordChannel: value || null })
        .then(function (out) { setWarnings((out && out.warnings) || []); done(); }).catch(failed);
    }

    function remove() {
      setBusy(true);
      setError("");
      props.onSend();
      request("/projects/" + encodeURIComponent(p.slug) + (archive ? "?archive_board=true" : ""), "DELETE")
        .then(function (out) { props.onRemoved(p.slug, out); done(); }).catch(failed);
    }

    function showUsage() {
      setBusy(true);
      setError("");
      request("/projects/" + encodeURIComponent(p.slug) + "/usage")
        .then(function (report) { setBusy(false); setUsage(report); })
        .catch(failed);
    }

    var actions;
    if (owner) {
      actions = null;           // The owner check refuses each write, and the usage here is of the old board.
    } else if (mode === "channel") {
      actions = h("div", { className: "ifp-row" },
        h(C.Input, { value: channel, placeholder: "channel id, empty to unbind",
                     onChange: function (event) { setChannel(event.target.value); } }),
        h(C.Button, { type: "button", disabled: busy, onClick: saveChannel }, "Save"),
        h(C.Button, { type: "button", disabled: busy, onClick: function () { setMode(""); setError(""); } }, "Cancel"));
    } else if (mode === "remove") {
      actions = h("div", { className: "ifp-root" },
        h("span", { className: "text-sm" },
          "Remove " + p.slug + " from the registry and unbind its channel? The clone and the board stay."),
        h("div", { className: "ifp-row" },
          h(C.Button, { type: "button", disabled: busy, onClick: function () { setArchive(!archive); } },
            archive ? "Board will be archived" : "Also archive the board"),
          h(C.Button, { type: "button", className: "ifp-danger", disabled: busy, onClick: remove }, "Confirm remove"),
          h(C.Button, { type: "button", disabled: busy, onClick: function () { setMode(""); setError(""); } }, "Cancel")));
    } else {
      actions = h("div", { className: "ifp-row" },
        h(C.Button, { type: "button", disabled: busy,
                      onClick: function () { setWarnings([]); setChannel(p.discordChannel || ""); setMode("channel"); } }, "Edit channel"),
        h(C.Button, { type: "button", disabled: busy, onClick: function () { setWarnings([]); showUsage(); } }, "Usage"),
        h(C.Button, { type: "button", disabled: busy, onClick: function () { setWarnings([]); setArchive(false); setMode("remove"); } }, "Remove"));
    }

    return h(React.Fragment, null,
      h("tr", null,
        h("td", null, h("div", { className: "ifp-row" }, h("strong", null, p.slug),
          h(C.Badge, null, "Runs on " + (owner || "this machine")),
          p.hold ? h(C.Badge, { title: p.hold.reason }, "On hold") : null)),
        h("td", null,
          h("div", null, forge.owner ? forge.type + " " + forge.owner + "/" + forge.repo : "-"),
          h("div", { className: "ifp-mono text-muted-foreground" }, p.path)),
        h("td", { className: "ifp-mono" }, text(p.board)),
        h("td", null, h(CardCounts, { cards: p.cards, owner: owner })),
        h("td", { className: "ifp-mono" }, text(p.discordChannel)),
        h("td", null, actions,
          error ? h("div", { className: "ifp-error", role: "alert" }, error) : null,
          warnings.map(function (warning, i) {
            return h("div", { key: i, className: "text-sm", role: "status" }, "Warning: " + warning);
          }))),
      usage && !owner ? h("tr", null, h("td", { colSpan: 6 },
        h(UsagePanel, { slug: p.slug, report: usage, onClose: function () { setWarnings([]); setUsage(null); } }))) : null);
  }

  function ClientTable(props) {
    return h(C.Card, null,
      h(C.CardHeader, null, h(C.CardTitle, null, props.client + " (" + props.projects.length + ")")),
      h(C.CardContent, null,
        h("div", { className: "ifp-projects-scroll" }, h("table", { className: "ifp-table" },
          h("thead", null, h("tr", null,
            ["Project", "Repository", "Board", "Cards by status", "Discord channel", ""].map(function (name, i) {
              return h("th", { key: i }, name);
            }))),
          h("tbody", null, props.projects.map(function (p) {
            return h(ProjectRow, { key: p.slug, project: p, onChanged: props.onChanged,
                                   onSend: props.onSend, onRemoved: props.onRemoved });
          })))),
        props.hasMachine || props.projects.some(otherOwner)
          ? h("p", { className: "text-sm text-muted-foreground" },
              "A project that runs on another machine is shown here only by name. Open the Projects page of the " +
              "desktop app or the Webapp for its status." +
              (props.hasMachine ? " To move a project, open the Projects page of the desktop app or the Webapp." : ""))
          : null));
  }

  // What the operator must know about the version in use (contract 12.68 and 12.72).
  function noticesOf(version) {
    var update = (version && version.update) || {};
    var open = Array.isArray(update.open) ? update.open : [];     // an older update.json has no `open`
    var notices = [];
    if (version && version.restart === true) notices.push(RESTART);
    // An older `projects.py` gives no `restartDue` (contract 12.185).
    else if (version && version.restartDue === true) notices.push(RESTART_DUE);
    if ((update.state === "stopped" || update.state === "failed") && update.message) notices.push(update.message);
    if (open.length) {
      notices.push((open.length === 1 ? "1 point needs" : open.length + " points need") + " a person: " + open.join("; ") + ".");
    }
    return notices;
  }

  // The quiet line at the foot of the list: the version, and why a new one waits.
  function footOf(version) {
    var update = (version && version.update) || {};
    return [version && version.message, update.state === "waiting" && update.message].filter(Boolean).join(" ");
  }

  function ProjectsPage() {
    var st = useState(null), projects = st[0], setProjects = st[1];
    var er = useState(""), error = er[0], setError = er[1];
    var ld = useState(true), loading = ld[0], setLoading = ld[1];
    var ad = useState(false), adding = ad[0], setAdding = ad[1];
    var ve = useState(null), version = ve[0], setVersion = ve[1];     // GET /version, or null
    var ma = useState(false), hasMachine = ma[0], setHasMachine = ma[1];
    // The lines of the warnings of the last add and remove (contract 12.175). The row of a removed project is gone, so
    // the page keeps them. They stay when the list loads again, until the next add, the next remove or `Refresh`.
    var li = useState([]), lines = li[0], setLines = li[1];

    function clearLines() { setLines([]); }
    function warned(slug, out) {
      var more = ((out && out.warnings) || []).map(function (warning) { return slug + ": " + warning; });
      setLines(function (old) { return old.concat(more); });
    }

    var load = useCallback(function () {
      // Once for each load, never in a loop. An older backend answers 404: then the page shows nothing (contract 12.68).
      request("/version").then(setVersion, function () { setVersion(null); });
      request("/machines").then(function (data) {
        setHasMachine(Array.isArray(data.machines) && data.machines.length > 0);
      }, function () { setHasMachine(false); });
      setLoading(true);
      // First the registry alone (fast), then again with the card counts (the script reads each board, contract 12.98).
      request("/projects?cards=false").then(function (quick) {
        setProjects(quick.projects);
        setError("");
        return request("/projects?cards=true");
      }).then(function (full) {
        setProjects(full.projects);
        setLoading(false);
      }).catch(function (err) {
        setError(messageOf(err));
        setLoading(false);
      });
    }, []);

    useEffect(function () { load(); }, [load]);

    var groups = named();
    (projects || []).forEach(function (p) {
      (groups[p.client] = groups[p.client] || []).push(p);
    });
    var clients = Object.keys(groups).sort();

    return h("div", { className: "ifp-root" },
      h(C.Card, null,
        h(C.CardHeader, null, h(C.CardTitle, null, "Projects")),
        h(C.CardContent, null,
          h("div", { className: "ifp-row" },
            h(C.Button, { type: "button", disabled: loading, onClick: function () { clearLines(); load(); } },
              loading ? "Loading" : "Refresh"),
            h(C.Button, { type: "button", onClick: function () { setAdding(!adding); } },
              adding ? "Hide the form" : "Add project"),
            h("span", { className: "text-sm text-muted-foreground" },
              "Registry, boards and Discord channels of issue-flow. Cards by status come from each board."),
          ),
          error ? h("div", { className: "ifp-error", role: "alert" }, error) : null)),
      lines.map(function (line, i) {
        return h("div", { key: "warning-" + i, className: "text-sm", role: "status" }, line);
      }),
      noticesOf(version).map(function (notice) {
        return h("div", { key: notice, className: "ifp-panel", role: "status" }, notice);
      }),
      adding ? h(AddForm, { onSend: clearLines,
                            onAdded: function (slug, out) { warned(slug, out); setAdding(false); load(); },
                            onCancel: function () { setAdding(false); } }) : null,
      projects !== null && !clients.length
        ? h(C.Card, null, h(C.CardContent, null,
            h("p", { className: "text-sm text-muted-foreground" }, "No project yet. Use Add project.")))
        : null,
      clients.map(function (client) {
        return h(ClientTable, { key: client, client: client, projects: groups[client], hasMachine: hasMachine, onChanged: load,
                                onSend: clearLines, onRemoved: warned });
      }),
      footOf(version)
        ? h("p", { className: "text-sm text-muted-foreground" }, footOf(version)) : null);
  }

  window.__HERMES_PLUGINS__.register("issue-flow-projects", ProjectsPage);
})();
