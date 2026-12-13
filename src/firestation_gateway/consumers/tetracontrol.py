import logging
from typing import Any, Literal
import requests
from pydantic import Field, SecretStr
from firestation_gateway import tetracontrol

from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    DigitString,
    Event,
    PluginParams,
)


LOGGER = logging.getLogger(__name__)

# TETRAcontrol accepts CONum (incident number) only in range 1-250
CONUM_MAX = 250

sds_callout_prototype = {
    "Ziel": "",
    "Text": "",
    "Typ": tetracontrol.TETRAcontrolSDSTyp.CALLOUT,
    "Prio": 1,
    "Flash": 1,
    "COPrio": 1,
    "CONum": 123,
}
sds_prototype = {
    "Ziel": "",
    "Text": "",
    "Typ": tetracontrol.TETRAcontrolSDSTyp.NORMAL,
    "Prio": 1,
    "Flash": 1,
}


class Tetracontrol(Consumer):
    type = "tetracontrol"

    class Params(PluginParams):
        url: str = Field(description="URL of the TETRAcontrol server")
        token: SecretStr = Field(description="TETRAcontrol user key")
        testmode: bool = Field(
            default=False, description="Only log, do not send any SDS"
        )

    class Action(ActionParams):
        type: Literal["callout", "normal"] = Field(
            default="normal", description="Send as callout or normal SDS"
        )
        dest: DigitString = Field(description="Destination ISSI or GSSI")
        text: str = Field(description="SDS text")
        sub: str = Field(
            default="",
            description="Sub groups, prepended to the text (callout only)",
        )

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        params: Any,
    ) -> None:
        super().__init__(name, emitter, events_config, params)
        self.params: Tetracontrol.Params
        self.testmode = self.params.testmode
        if self.testmode:
            LOGGER.warning(
                "Tetracontrol: Testmode enabled! No real alarm is sent."
            )
        self.tetracontrol = tetracontrol.TETRAcontrolClient(
            self.params.url, self.params.token.get_secret_value()
        )
        # counter for all alarm events
        self.alarm_number = 1

        if not self.testmode:
            # test connection to tetracontrol. TODO: remove later
            try:
                r = self.tetracontrol.device_status()
                LOGGER.info(r.text)
            except requests.exceptions.ConnectionError as e:
                LOGGER.error(e)
            except requests.exceptions.HTTPError as e:
                LOGGER.error(e)
            except requests.exceptions.InvalidURL as e:
                LOGGER.error(e)

    def handle(self, event: Event, action: "Tetracontrol.Action") -> None:
        if action.type == "callout":
            sds = sds_callout_prototype.copy()
            # only callout support CONum and sub
            sds["CONum"] = self.alarm_number
            text = action.sub
            # wrap around to stay within the valid CONum range
            self.alarm_number = self.alarm_number % CONUM_MAX + 1
        else:
            sds = sds_prototype.copy()
            text = ""

        sds["Text"] = text + action.text
        sds["Ziel"] = action.dest

        LOGGER.info(sds)
        if not self.testmode:
            try:
                r = self.tetracontrol.sds(sds)
                LOGGER.info(r.text)
            except requests.exceptions.ConnectionError as e:
                LOGGER.error(e)
            except requests.exceptions.HTTPError as e:
                LOGGER.error(e)
