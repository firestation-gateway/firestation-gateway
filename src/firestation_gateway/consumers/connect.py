import copy
import logging
import datetime
from typing import Any, Optional
import requests
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from firestation_gateway import connectapi

from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    DeliveryError,
    DigitString,
    Event,
    NumberText,
    RetryableError,
    RetryParams,
)

from .http import temporary_errors


LOGGER = logging.getLogger(__name__)


operation = {
    "Start": "",
    "Status": "new",
    "AlarmEnabled": True,
    "Keyword": "F-RWM",
    "Address": {
        "Street": "Hauptstr.",
        "HouseNumber": "112",
        "ZipCode": "112112",
        "City": "Musterstadt",
    },
    "Source": "Pi Fwh Musterstadt",
    "Facts": "Meldereingang",
    "Ric": "0000000",
    "Properties": [{"Key": "Quelle-intern", "Value": "Rasp Pi Fwh"}],
}


class Address(BaseModel):
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    street: str = Field(default="", description="Street")
    housenumber: str = Field(default="", description="House number")
    zipcode: NumberText = Field(default="", description="Zip code")
    city: str = Field(default="", description="City")


class Connect(Consumer):
    type = "connect"

    class Params(RetryParams):
        token: SecretStr = Field(description="Connect API token")
        testmode: bool = Field(
            default=False, description="Only log, do not send any operation"
        )
        url: str = Field(
            default="https://connectapi.feuersoftware.com",
            description="URL of the Connect API",
        )

    class Action(ActionParams):
        ric: Optional[DigitString] = Field(default=None, description="RIC")
        keyword: Optional[str] = Field(
            default=None, description="Keyword, e.g. F-RWM"
        )
        facts: Optional[str] = Field(default=None, description="Facts")
        source: Optional[str] = Field(
            default=None, description="Source of the operation"
        )
        address: Optional[Address] = Field(
            default=None, description="Address of the operation"
        )
        properties: Optional[list[dict[str, Any]]] = Field(
            default=None,
            description="Additional properties, e.g. "
            "[{Key: Achtung, Value: Text}]",
        )

    def setup(self) -> None:
        self.params: Connect.Params
        self.testmode = self.params.testmode
        if self.testmode:
            LOGGER.warning(
                "ConnectApi: Testmode enabled! No real alarm is sent."
            )
        self.connectapi = connectapi.ConnectApiClient(
            self.params.token.get_secret_value(), self.params.url
        )

    def handle(self, event: Event, action: "Connect.Action") -> None:
        # deep copy: the nested 'Address' dict is modified below
        op = copy.deepcopy(operation)
        op["Start"] = datetime.datetime.now().isoformat()
        op["Ric"] = action.ric
        op["Keyword"] = action.keyword
        op["Facts"] = action.facts
        op["Source"] = action.source
        if action.address:
            op["Address"]["Street"] = action.address.street
            op["Address"]["HouseNumber"] = action.address.housenumber
            op["Address"]["ZipCode"] = action.address.zipcode
            op["Address"]["City"] = action.address.city
        if action.properties:
            op["Properties"] = action.properties

        LOGGER.info(op)
        if not self.testmode:
            try:
                send = temporary_errors(self.connectapi.send_operation)
                self.retry(send, op)
            except RetryableError as e:
                raise DeliveryError(
                    f"Operation not sent (gave up): {e}"
                ) from e
            except requests.RequestException as e:
                raise DeliveryError(f"Operation not sent: {e}") from e
