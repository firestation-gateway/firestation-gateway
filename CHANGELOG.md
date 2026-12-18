# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.0.0] - not released yet

### Added

  - Consumer(connect): Add "properties" to send_operation.
  - Plugin base classes (`Producer`, `Consumer`, `Event`) and support for
    external plugins via entry points.
  - Plugin parameters are described by schemas (`Params`, `Action`).
  - Configuration format version 2: a new `routes` section connects events
    of producers with actions of consumers. An event can trigger any number
    of actions, also several of the same consumer.
  - Secrets (e.g. tokens) can be stored in `secrets.yaml` and referenced with
    `!secret <name>`. New option `--secrets`.
  - New option `--migrate-config` to convert a configuration to version 2.
  - New option `--check-config` to validate a configuration file.
  - New option `--schema` to output the JSON schema of all plugin types.
  - The gateway stops with exit code 1 if a plugin is unhealthy (thread
    died, producer hangs, consumer busy too long), so systemd restarts it.
  - systemd notify support (`Type=notify`, `WatchdogSec=`).
  - Consumer(tetracontrol, connect): Retry after temporary errors
    (parameters `retries`, `retry_delay`).
  - Reload the configuration on SIGHUP without restarting the process. An
    invalid configuration is not used.
  - Status file `status.json` (state, health, last events and deliveries),
    new option `--status-file`.
  - Producer(schedule): New producer type for events at fixed times (e.g. a
    weekly test alarm).
  - Configuration documentation (German) in `docs/configuration.md`,
    generated with `make doc`.
  - New web front-end `firestation-gw-web` (optional extra `web`, replaces
    the PHP front-end), running as a separate process:
      - Login with changeable admin password, HTTPS by default with a
        self-signed certificate (plain HTTP only with `--http`).
      - Status of the gateway and log, following the newest entries.
      - Edit producers, consumers, routes and secrets with forms generated
        from the parameter schemas; backups of the last 10 versions.
      - View, edit, upload and download the configuration as YAML.
      - Start, stop and restart the gateway service. Needs a polkit rule,
        which the installer adds.
      - Help page with the configuration documentation.

### Changed

  - Plugin API: the producer event payload is an `Event` instance, consumers
    implement `handle(event, action)`.
  - Producer(genius, generic-input): `line` is required.
  - Consumer(connect): `keyword` is required, and `city` if an address is
    given. The Connect API rejects operations without them.
  - Plugin API: plugins override `setup()` instead of `__init__()`. Events
    are passed by a router instead of pyee (dependency removed).
  - The configuration is validated completely before start. All errors are
    reported with their location; the gateway does not start with an
    invalid configuration.

### Fixed

  - Consumer(connect): The `url` parameter is used.
  - Consumer(connect): No address is sent if none is configured, instead of
    the placeholder address "Hauptstr. 112, Musterstadt".
  - Producer(generic-input): Bias `disable` is accepted.
  - Stop cleanly on SIGTERM. Queued events (e.g. an alarm right before a
    restart) are handled before stopping.
  - GPIO lines are released when the plugins stop. A reload with GPIO
    plugins (generic-input, genius, generic-output) failed with "Device or
    resource busy" and the gateway exited.
  - Web front-end: Lists of texts (e.g. `at` of schedule) are shown as
    `["07:30", "19:00"]` with all texts quoted, instead of quoting only
    some of them. Format errors have a matching message instead of always
    "Nur Ziffern erlaubt.", e.g. for an unquoted time like `10:05`.
  - Web front-end: Quotes typed around an identifier (`dest`, `ric`,
    `zipcode`) are removed, also the browser accepts them now; the form
    help no longer asks for quotes, only the documentation of the YAML
    file does.
  - A GPIO line used by two plugins (same `path` and `line`) is a
    configuration error. The gateway could not open it a second time and
    did not start ("Device or resource busy"), e.g. after a reboot; the
    web front-end saved such a configuration. Plugins name such resources
    in the new class method `resources()`.
  - Consumer(generic-output): The help texts of `default_value` and
    `value` explain the values and that `default_value` is also set after
    each reload.
  - Web front-end: Invalid YAML in a list field is reported as such and
    shown again, instead of "Pflichtfeld." and an empty field.

### Migration

  - IDs like `dest` (tetracontrol), `ric` and `zipcode` (connect) must be
    quoted, e.g. `dest: "0123456"`. `ric` is free text like in the Connect
    API, e.g. `ric: "1234567_12"`.
  - Actions of connect need a `keyword`, and an address needs a `city`.
  - Unknown keys, unknown types and consumer events which no producer emits
    are errors now.
  - Run `firestation-gw --check-config --config config.yaml` after the update.
  - Configurations of version 1 are still loaded. Convert them with
    `firestation-gw --migrate-config --config config.yaml`.

## [1.0.1] - 2026-12-13

### Fixed

  - Consumer(tetracontrol): Fix consumer crash after 250 callouts (CONum overflow).
  - Consumer: Unhandled errors in an event handler no longer stop the consumer thread.
  - Consumer(connect): Fix address of a previous event being sent with later events.

## [1.0.0] - 2026-03-12

  - Initial release

[2.0.0]: https://github.com/firestation-gateway/firestation-gateway/tree/2.0.0
[1.0.1]: https://github.com/firestation-gateway/firestation-gateway/tree/1.0.1
[1.0.0]: https://github.com/firestation-gateway/firestation-gateway/tree/1.0.0
