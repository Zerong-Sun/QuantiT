import { Component, useEffect, useRef, useState, type ErrorInfo, type ReactNode } from "react";
import type { ViewerConfigUpdate } from "@finos/perspective-viewer";
import { loadPerspective } from "./perspectiveBoot";
import "./perspectiveBoard.css";

export type PerspectiveRow = Record<string, string | number | boolean | null>;

type ViewerElement = HTMLElement & {
  load: (table: unknown) => Promise<void>;
  restore: (config: ViewerConfigUpdate) => Promise<void>;
};

type PerspectiveTable = { delete: () => Promise<void> };

class PerspectiveGuard extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: "" };
  static getDerivedStateFromError(error: Error) {
    return { error: error.message || String(error) };
  }
  componentDidCatch(error: Error, _info: ErrorInfo) {
    console.error(error);
  }
  render() {
    if (this.state.error) return <p role="alert">透视组件未能启动。{this.state.error}</p>;
    return this.props.children;
  }
}

function PerspectiveInner({
  rows,
  title,
  config,
}: {
  rows: PerspectiveRow[];
  title: string;
  config?: ViewerConfigUpdate;
}) {
  const viewer = useRef<ViewerElement | null>(null);
  const tableRef = useRef<PerspectiveTable | null>(null);
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);
  const view = config ?? { plugin: "Datagrid", settings: true };

  useEffect(() => {
    let cancelled = false;
    setError("");
    setReady(false);
    if (!rows.length) return;
    (async () => {
      try {
        const worker = await loadPerspective();
        const created = await worker.table(rows);
        if (cancelled) {
          await created.delete();
          return;
        }
        tableRef.current = created;
        setReady(true);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      cancelled = true;
      const current = tableRef.current;
      tableRef.current = null;
      if (current) void current.delete();
    };
  }, [rows]);

  useEffect(() => {
    const node = viewer.current;
    const table = tableRef.current;
    if (!ready || !node || !table) return;
    void node.load(table).then(() => node.restore(view)).catch((err: unknown) => {
      setError(err instanceof Error ? err.message : String(err));
    });
  }, [ready, view]);

  return (
    <section className="psp-board" aria-label={title}>
      <header>
        <h2>{title}</h2>
        <p>可自由分组、排序、筛选，并在表格、热力图和图表之间切换。仅供研究查看。</p>
      </header>
      {!rows.length ? <p className="psp-empty">当前没有可透视的样本。</p> : null}
      {error ? <p role="alert">透视组件未能启动。{error}</p> : null}
      {rows.length > 0 && !error ? <perspective-viewer ref={viewer as never} /> : null}
    </section>
  );
}

export function PerspectiveBoard(props: {
  rows: PerspectiveRow[];
  title: string;
  config?: ViewerConfigUpdate;
}) {
  return (
    <PerspectiveGuard>
      <PerspectiveInner {...props} />
    </PerspectiveGuard>
  );
}
