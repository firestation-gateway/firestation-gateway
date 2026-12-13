# Firestation Gateway

The Firestation Gateway application is used to detect events and respond to them.

The architecture is based on the producer and consumer model.

Each consumer can respond to one or more events. For example, when a smoke detector system is active (**generic-input**), an alarm can be sent via the Tetracontrol server (**tetracontrol**), or an output (**generic-output**) can be switched that is connected to another alarm input for a different system.


Producer types:
  - **generic-input** Detects an event at an input
  - **genius** Funkhandtaster Genius

Cosumer:
  - **generic-output** Switches an output.
  - **generic-printout** Only outputs a message to the log. Ideal for testing events without activating the debug log.
  - **tetracontrol** Send SDS over Tetracontrol Server.
  - **connect** Feuersoftware API for create new operation.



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
