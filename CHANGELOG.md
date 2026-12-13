# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

  - Consumer(connect): Add "properties" to send_operation.
  - Plugin base classes (`Producer`, `Consumer`, `Event`) and support for
    external plugins via entry points.
  - Plugin parameters are described by schemas (`Params`, `Action`).

### Changed

  - Plugin API: the producer event payload is an `Event` instance, consumers
    implement `handle(event, action)`.
  - Producer(genius, generic-input): `line` is required.

### Fixed

  - Consumer(connect): The `url` parameter is used.
  - Producer(generic-input): Bias `disable` is accepted.

### Migration

  - IDs like `dest` (tetracontrol), `ric` and `zipcode` (connect) must be
    quoted, e.g. `dest: "0123456"`.

## [1.0.1] - 2026-12-13

### Fixed

  - Consumer(tetracontrol): Fix consumer crash after 250 callouts (CONum overflow).
  - Consumer: Unhandled errors in an event handler no longer stop the consumer thread.
  - Consumer(connect): Fix address of a previous event being sent with later events.

## [1.0.0] - 2026-03-12

  - Initial release

[1.0.1]: https://github.com/firestation-gateway/firestation-gateway/tree/1.0.1
[1.0.0]: https://github.com/firestation-gateway/firestation-gateway/tree/1.0.0
