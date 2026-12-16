# Stateful Button System (`STATEFUL_BUTTON_IMPLEMENTATION.md`)

Implemented natively in [`ui/components/stateful_button.py`](ui/components/stateful_button.py) as `StatefulButton(QPushButton)`. Zero external animation/React packages.

---

## 1. Visual & Functional States

| State | Trigger | Behaviour |
|---|---|---|
| `idle` | Default / reset | Standard design-system role (`primaryButton` Coral, `cyprusButton` Cyprus, `dangerButton`, etc.) |
| `loading` | Real async task starts | Inline `QPainter` rotating arc spinner, locked `minimumWidth` (zero layout shift), blocks duplicate clicks/Enter/Space while busy |
| `success` | Real task succeeds | Inline checkmark + brief label, auto-returns to `idle` after `1600 ms` |
| `error` | Real task fails | Inline `X` mark + clear failure label; clickable to retry |
| `cancelled` | User cancels / aborts | Returns immediately to clean `idle` state |

## 2. Wired Real Async Actions

- `MediaLibraryPanel`: **`+ Import`** (`import_btn`), **`Build Proxy`** (`gen_proxy_btn`)
- `TimelineEditorPanel`: **`Render Preview`** (`preview_seq_btn`)
- `InspectorPanel`: **`Preview`** (`refresh_btn`)
- `GeminiAssistantPanel`: **`Ask AI`** (`send_btn`), **`Preview`** (`preview_prop_btn`)
- `RenderQueuePanel`: **`Start Queue`** (`start_btn`)

No dummy delays, fake timers, or fabricated success states are used anywhere. Animation timers stop immediately on `idle`/`success`/`error` or `hideEvent()`, and reduced-motion preferences are honored via `is_reduced_motion_enabled()`.
