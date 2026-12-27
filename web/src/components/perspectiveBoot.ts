import perspective from "@finos/perspective";
import perspective_viewer from "@finos/perspective-viewer";
import "@finos/perspective-viewer-datagrid";
import "@finos/perspective-viewer-d3fc";
import "@finos/perspective-viewer/dist/css/pro.css";
import "@finos/perspective-viewer/dist/css/themes.css";
import "@finos/perspective-viewer-datagrid/dist/css/perspective-viewer-datagrid.css";
import "@finos/perspective-viewer-d3fc/dist/css/perspective-viewer-d3fc.css";

import SERVER_WASM from "@finos/perspective/dist/wasm/perspective-server.wasm?url";
import CLIENT_WASM from "@finos/perspective-viewer/dist/wasm/perspective-viewer.wasm?url";

let ready: Promise<Awaited<ReturnType<typeof perspective.worker>>> | null = null;

export function loadPerspective() {
  if (!ready) {
    ready = Promise.all([
      perspective.init_server(fetch(SERVER_WASM)),
      perspective_viewer.init_client(fetch(CLIENT_WASM)),
    ]).then(() => perspective.worker());
  }
  return ready;
}
