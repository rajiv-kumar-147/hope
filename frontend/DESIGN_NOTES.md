# Hope frontend design contract

- **User:** A solo media operator supervising creation, review, publishing, and recovery throughout a workday.
- **Outcome:** Understand what is running, what needs attention, and what can safely happen next without reading raw JSON. Reduce anxiety around stalled jobs, accidental publishing, and lost context.
- **Context:** Desktop-first sustained work with frequent interruptions, keyboard use, and occasional phone triage. Network and provider failures are expected.
- **Posture:** Sovereign operations console. Compact, quiet, dark-first, and task-led.
- **Visual system:** Graphite canvas, steel-blue selection, amber attention, red failure, green completion. System sans-serif for readable controls; local monospace only for IDs and developer data. Borders and status rails carry structure instead of decorative cards.
- **Layout:** Persistent left navigation, compact command bar, list/detail workbench, and mobile single-column reflow. Detail state stays in the URL.
- **Motion:** Only short response transitions. No reveals, scroll effects, or decorative movement.
- **Assumptions:** One trusted operator; no authentication or multi-user ownership UI; backend timestamps are UTC-like ISO values; polling is the current transport.
