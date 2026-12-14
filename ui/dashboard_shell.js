(function () {
  "use strict";
  var SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK || !window.__HERMES_PLUGINS__) return;

/*@@CORE@@*/

  var BASE = "/api/plugins/cockpit";

  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET" };
    if (opts.body !== undefined) {
      init.body = JSON.stringify(opts.body);
      init.headers = { "Content-Type": "application/json" };
    }
    return SDK.fetchJSON(BASE + path, init);
  }

  function copyText(value) {
    if (!navigator.clipboard || !navigator.clipboard.writeText) return Promise.resolve(false);
    return navigator.clipboard.writeText(value).then(function () { return true; }, function () { return false; });
  }

  var cockpit = createCockpit({ React: SDK.React, api: api, copyText: copyText });
  window.__HERMES_PLUGINS__.register("cockpit", cockpit.App);
})();
