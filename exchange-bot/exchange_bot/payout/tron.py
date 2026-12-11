from __future__ import annotations

from exchange_bot.payout.base import (
    USDT_DECIMALS,
    USDT_TRC20_CONTRACT,
    PayoutRequest,
    PayoutResult,
    Settlement,
    TransferGateway,
    to_chain_units,
)
from exchange_bot.providers.base import ProviderError


class GatewaySettlement(Settlement):
    """Отправка напрямую в сеть через переданный шлюз. Повтор — только тем же ключом."""

    automatic = True

    def __init__(self, gateways: dict[tuple[str, str], TransferGateway]) -> None:
        self.gateways = gateways

    async def send(self, request: PayoutRequest) -> PayoutResult:
        gateway = self.gateways.get((request.asset.upper(), request.network.upper()))
        if gateway is None:
            return PayoutResult(
                state="failed",
                error=f"no hot wallet for {request.asset} {request.network}",
            )
        try:
            txid = await gateway.transfer(request)
        except Exception as exc:
            return PayoutResult(state="failed", error=str(exc))
        if not txid:
            return PayoutResult(state="failed", error="chain gateway returned an empty txid")
        return PayoutResult(state="broadcast", txid=txid)


class TrongridTrc20Gateway:
    """USDT TRC20 через TronGrid. Ключ остаётся только в этом объекте и не пишется в логи.

    Нужен пакет tronpy. Узел обязан вернуть тот же txid при повторе idempotency_key —
    сам Tron этого не умеет, поэтому бот не вызывает transfer второй раз,
    пока заявка в статусе sending.
    """

    def __init__(
        self,
        *,
        private_key: str,
        api_url: str = "https://api.trongrid.io",
        api_key: str = "",
        contract: str = USDT_TRC20_CONTRACT,
        fee_limit: int = 30_000_000,
    ) -> None:
        key = private_key.strip().removeprefix("0x")
        if len(key) != 64:
            raise ProviderError("TRON_PRIVATE_KEY must be 32 bytes hex")
        self._private_key = key
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.contract = contract
        self.fee_limit = fee_limit

    async def transfer(self, request: PayoutRequest) -> str:
        if request.asset.upper() != "USDT" or request.network.upper() != "TRC20":
            raise ProviderError("Trongrid gateway sends only USDT TRC20")
        amount = to_chain_units(request.amount, USDT_DECIMALS)
        try:
            from tronpy import Tron
            from tronpy.keys import PrivateKey
            from tronpy.providers import HTTPProvider
        except ImportError as exc:
            raise ProviderError("install tronpy to send USDT TRC20 from the bot") from exc
        provider = HTTPProvider(self.api_url, api_key=self.api_key or None)
        client = Tron(provider=provider)
        try:
            key = PrivateKey(bytes.fromhex(self._private_key))
            owner = key.public_key.to_base58check_address()
            contract = await client.get_contract(self.contract)
            builder = await contract.functions.transfer.with_owner(owner)(request.to_address, amount)
            transaction = await builder.fee_limit(self.fee_limit).build()
            result = await transaction.sign(key).broadcast()
        finally:
            await client.close()
        if isinstance(result, dict) and result.get("result") is False:
            raise ProviderError(str(result.get("message") or result.get("code") or "Tron rejected the broadcast"))
        txid = getattr(result, "txid", None) or (result.get("txid") if isinstance(result, dict) else None)
        if not txid:
            raise ProviderError("Tron broadcast did not return a txid")
        return str(txid)
