# Firestation Gateway

The Firestation Gateway application is used to detect events and respond to them.

The architecture is based on the producer and consumer model.

Producers detect events, consumers execute actions. Routes connect an
event of a producer with any number of actions. For example, when a smoke detector system is active (**generic-input**), an alarm can be sent via the Tetracontrol server (**tetracontrol**), and an output (**generic-output**) can be switched that is connected to another alarm input for a different system.


Producer types:
  - **generic-input** Detects an event at an input
  - **genius** Funkhandtaster Genius

Cosumer:
  - **generic-output** Switches an output.
  - **generic-printout** Only outputs a message to the log. Ideal for testing events without activating the debug log.
  - **tetracontrol** Send SDS over Tetracontrol Server.
  - **connect** Feuersoftware API for create new operation.



## Configuration

All parameters are described in the configuration documentation (German):
[docs/configuration.md](docs/configuration.md). It is generated from the
parameter schemas with `make doc`, the texts are in
`src/firestation_gateway/web/texts_de.yaml`.

Output an example configuration:

```sh
firestation-gw --generate-config > config.yaml
```

A configuration consists of the producers, the consumers and the routes:

```yaml
version: 2
producers:
  - name: RWM
    type: genius
    params: {line: 22}
consumers:
  - name: Tetracontrol
    type: tetracontrol
    params:
      url: "http://tetracontrol.local"
      token: !secret tetracontrol_token
routes:
  - producer: RWM
    event: alarm
    actions:
      - consumer: Tetracontrol
        params: {type: callout, dest: "1234567", text: "F-RWM"}
```

IDs like ISSI/GSSI, RIC and zip codes must be quoted, otherwise YAML reads
them as numbers and drops leading zeros.

Secrets like tokens are stored in `secrets.yaml` next to the configuration
(or a file given with `--secrets`) and referenced with `!secret <name>`.
The file should only be readable by the user of the gateway
(`chmod 600 secrets.yaml`):

```yaml
tetracontrol_token: "..."
```

Validate a configuration without starting the gateway. All errors are
reported with their location:

```sh
firestation-gw --check-config --config config.yaml
```

The JSON schema of all plugin types (events, parameters, descriptions)
can be printed with `firestation-gw --schema`.

A configuration of version 1 (actions in the `events` section of each
consumer) is still loaded, but should be converted. This creates a backup
of the original file and moves the tokens to the secrets file:

```sh
firestation-gw --migrate-config --config config.yaml
```

## Web front-end

An optional web front-end shows the status of the gateway and its log,
and edits the configuration and secrets (with forms generated from the
parameter schemas, so plugins get their forms automatically).
It runs as a separate process, so a problem in the front-end does not
affect the alarm handling:

```sh
pip install firestation-gateway[web]
firestation-gw-web --config config.yaml --set-password
firestation-gw-web --config config.yaml
```

The front-end uses HTTPS (port 8080). Without `--cert`/`--key` a
self-signed certificate is created on the first start (`web-cert.pem`,
`web-key.pem` next to the configuration; requires `openssl`), so the
browser shows a warning once. Plain HTTP only with `--http` (testing).

The password is stored as scrypt hash in `web.yaml` next to the
configuration. Reading the log requires membership in the group
`systemd-journal`.

## Plugins

Additional producer and consumer types can be provided by other Python
packages. A plugin derives from `firestation_gateway.plugin.Producer` or
`firestation_gateway.plugin.Consumer` and is registered via an entry point
in the plugin's `pyproject.toml`. The entry point name is the type name
used in the configuration:

```toml
[project.entry-points."firestation_gateway.producers"]
my-input = "my_package.my_module:MyInput"

[project.entry-points."firestation_gateway.consumers"]
my-output = "my_package.my_module:MyOutput"
```

Built-in types cannot be replaced by a plugin.

Parameters are described with pydantic models. `Params` holds the
parameters of a plugin instance (`params` in the configuration),
`Action` the parameters of an action of a consumer (`params` of an action
in a route). Plugins do not override `__init__()`, but `setup()`; the
validated parameters are available as `self.params`.

A plugin that opens something only one user can have (e.g. a GPIO line)
releases it in `close()`: a reload stops all plugins and starts them
again, and the line must be free by then. It also names it in the class
method `resources()` (e.g. with `gpio_resource()`), so a configuration
in which two plugins use the same line is rejected instead of failing
at start with "Device or resource busy":

```python
from pydantic import Field

import requests
from firestation_gateway.consumers.http import temporary_errors
from firestation_gateway.plugin import (
    ActionParams, Consumer, DigitString, Event, PluginParams, Producer,
    RetryParams, gpio_resource,
)


class MyInput(Producer):
    type = "my-input"
    events = ("alarm", "idle")

    class Params(PluginParams):
        line: int = Field(ge=0, description="GPIO line number")
        path: str = Field(default="/dev/gpiochip0", description="GPIO chip")

    @classmethod
    def resources(cls, params):
        return gpio_resource(params.path, params.line)

    def setup(self):
        self.pin = open_gpio(self.params.path, self.params.line)

    def close(self):
        self.pin.close()

    def run(self):
        while self.running:
            self.heartbeat()  # health check: detects a hanging loop
            ...
            self.emit("alarm")


class MyOutput(Consumer):
    type = "my-output"

    class Params(RetryParams):  # adds 'retries' and 'retry_delay'
        url: str = Field(description="Server URL")

    class Action(ActionParams):
        dest: DigitString = Field(description="Destination")

    def handle(self, event: Event, action: "MyOutput.Action") -> None:
        # retried on connection errors, timeouts and HTTP 429/5xx
        self.retry(temporary_errors(requests.post), self.params.url)
```

The gateway checks the health of all plugins every second: the thread
must be running, a producer calling `heartbeat()` must call it at least
every 10 s, and a consumer must not handle a single event longer than
300 s. Otherwise the gateway stops with exit code 1 and systemd restarts
it.
