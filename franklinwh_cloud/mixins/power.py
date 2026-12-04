"""Power control and grid status API methods."""

import json
import logging

from franklinwh_cloud.models import GridStatus

from franklinwh_cloud.log_redaction import _redact_url, _redact_secrets

logger = logging.getLogger("franklinwh_cloud")


class PowerMixin:
    """Grid status, power control, and PCS settings."""

    async def set_grid_status(self, status: GridStatus, soc: int = 5):
        """Set the grid status of the FranklinWH gateway.

        Parameters
        ----------
        status : GridStatus
            The desired grid status to set.
        """
        url = self.url_base + "hes-gateway/terminal/updateOffgrid"
        payload = {
            "gatewayId": self.gateway,
            "offgridSet": int(status != GridStatus.NORMAL),
            "offgridSoc": soc,
        }
        await self._post(url, json.dumps(payload))

    async def get_grid_status(self):
        """Get the offgrid reason codes.

        Returns
        -------
        dict
            offgridSet: 1 = Go Off-Grid requested, 0 = No Off-Grid request
            offGridState: 1 = Simulated Off-Grid, 0 = Grid Connected
        """
        url = self.url_base + "hes-gateway/terminal/selectOffgrid"
        params = {"gatewayId": self.gateway, "type": 0}
        data = await self._get(url, params)
        return data

    async def get_power_control_settings(self):
        """Get PCS Battery Grid Import, Grid Export and Solar PV settings.

        https://www.franklinwh.com/support/overview/grid-charge--export/
        """
        url = self.url_base + f"hes-gateway/terminal/tou/getPowerControlSetting?gatewayId={self.gateway}"
        data = await self._get(url, None)
        return data

    async def set_power_control_settings(self, globalGridDischargeMax, globalGridChargeMax):
        """Set PCS Battery Global Grid Import, Grid Export and Solar PV settings.

        https://www.franklinwh.com/support/overview/grid-charge--export/

        Parameters
        ----------
        globalGridDischargeMax : float
            -1 = Unlimited, 0 = Disabled, >= 0.1 = kW limit
        globalGridChargeMax : float
            -1 = Unlimited, 0 = Disabled, >= 0.1 = kW limit
        """
        logger.debug(f"set_power_control_settings: globalGridChargeMax    = {globalGridChargeMax}")
        match globalGridChargeMax:
            case -1:
                option = "Unlimited grid charging set"
            case 0:
                option = "DISABLED: No Grid discharging/export"
            case _:
                option = "Invalid value supplied - must be -1,0 or in the range of >= 0.1 to 100000 only"
                if float(globalGridChargeMax):
                    globalGridChargeMax = float(globalGridChargeMax)
                    if globalGridChargeMax < 0.1 or globalGridChargeMax > 100000:
                        option = "value specified be >= 0.1 kw to 100000.0 kW"
                    else:
                        option = "Grid charging permitted"

        logger.debug(f"set_power_control_settings: globalGridDischargeMax = {option}")

        logger.debug(f"set_power_control_settings: globalGridChargeMax    = {globalGridDischargeMax}")
        match globalGridDischargeMax:
            case -1:
                option = "Unlimited grid discharging set"
            case 0:
                option = "Solar only (and no battery) export"
            case _:
                option = "Invalid value supplied - must be -1,0 or in the range of >= 0.1 to 100000 only"
                if float(globalGridDischargeMax):
                    globalGridDischargeMax = float(globalGridDischargeMax)
                    if globalGridDischargeMax < 0.1 or globalGridDischargeMax > 100000:
                        option = "value specified be >= 0.1 kw to 100000.0 kW"
                    else:
                        option = "Exporting is limited to {globalGridDischargeMax}"

        logger.debug(f"set_power_control_settings: globalGridChargeMax = {option}")

        url = self.url_base + f"hes-gateway/terminal/tou/setPowerControl?gatewayId={self.gateway}"
        payload = {
            "gatewayId": self.gateway,
            "globalGridDischargeMax": globalGridDischargeMax,
            "globalGridChargeMax": globalGridChargeMax,
        }
        logger.debug(f"setPowerControlSetting: Sending request to set PCS Power Control settings URL: {_redact_url(url)} with payload: {_redact_secrets(payload)}")
        data = await self._post(url, payload)
        return data

    async def get_pcs_hintinfo(self, dispatchIdList):
        """Get PCS Hint Information.

        Retrieves the desired power settings associated with the TOU dispatch
        codes in the current schedule.

        Parameters
        ----------
        dispatchIdList : list[int] | int
            TOU dispatch code IDs to query (e.g. [6, 8]). A single int is
            sent as a one-item list.

        Returns
        -------
        dict
            PCS capability hints for the specified dispatch IDs

        Notes
        -----
        The body key is ``dispatchIdLst`` (sic), a flat list of ints, as the
        app sends it in 29/29 captures (app 2.4.1-2.26.1). Before 2026-12-05
        the library sent ``dispatchIdList`` wrapped in a second list.
        """
        url = self.url_base + "hes-gateway/terminal/tou/getPcsHintInfo"
        params = {}
        payload = {
            "gatewayId": self.gateway,
            "dispatchIdLst": ([dispatchIdList] if isinstance(dispatchIdList, int)
                              else list(dispatchIdList)),
        }
        res = await self._post(url, payload=payload, params=params)
        return res
