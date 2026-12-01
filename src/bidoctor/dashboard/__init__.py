"""The dashboard (0.3): a page made on request from the monitor's store.

``data`` builds the versioned ``bi-doctor/dashboard`` document from a read-only store and
knows nothing about the page; the page draws only from that document. A future local web
server could serve the same document (docs/design/0.3-dashboard.md, D1).
"""
