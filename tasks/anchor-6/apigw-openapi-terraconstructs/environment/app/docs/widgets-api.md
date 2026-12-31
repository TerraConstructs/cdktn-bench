# Widgets API

Client apps use three operations on widgets:

- **List widgets** -- `GET /widgets` returns every widget (200).
- **Create a widget** -- `POST /widgets` creates one (201).
- **Get a widget** -- `GET /widgets/{id}` returns the widget with that
  id (200), or 404 if there is none.

Each operation has its own handler, so the three can be changed and
released independently.
