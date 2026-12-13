import copy
import logging
import datetime
from typing import Annotated, Any, Optional
import requests
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError
from firestation_gateway import connectapi

from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    DeliveryError,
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
    city: str = Field(
        default="",
        description="City, required if an address is given",
        validate_default=True,
    )

    @field_validator("city")
    @classmethod
    def _city_required(cls, value: str, info: ValidationInfo) -> str:
        # the API rejects an address without city, the alarm would be lost;
        # info.data: the fields above (street, housenumber, zipcode)
        if not value.strip() and any(info.data.values()):
            raise PydanticCustomError(
                "missing", "Field required if an address is given"
            )
        return value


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
        # free text in the API, e.g. with a sub-address: 1231234_23
        ric: Optional[NumberText] = Field(default=None, description="RIC")
        # required by the API, the alarm would be lost without it
        keyword: Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1)
        ] = Field(description="Keyword, e.g. F-RWM")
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
        # deep copy: never modify the nested values of the template
        op = copy.deepcopy(operation)
        op["Start"] = datetime.datetime.now().isoformat()
        op["Ric"] = action.ric
        op["Keyword"] = action.keyword
        op["Facts"] = action.facts
        op["Source"] = action.source
        # the API accepts operations without address, but not an empty one
        if action.address and any(action.address.model_dump().values()):
            op["Address"] = {
                "Street": action.address.street,
                "HouseNumber": action.address.housenumber,
                "ZipCode": action.address.zipcode,
                "City": action.address.city,
            }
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
