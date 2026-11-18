import hmac
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Security, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from trading import __version__
from trading.alpaca_rest import AlpacaApiError
from trading.controller import TradingController

_bearer_scheme = HTTPBearer(auto_error=False)


class ManualOrderRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=12)
    side: Literal["buy", "sell"]
    qty: int = Field(..., gt=0, le=1000)


class BudgetUpdateRequest(BaseModel):
    budget: float = Field(..., gt=0)


class StrategyToggleRequest(BaseModel):
    enabled: bool


class HaltRequest(BaseModel):
    reason: str = Field("Soft-Halt via API", min_length=1, max_length=200)

class BackfillRequest(BaseModel):
    symbols: list[str] | None = None
    lookback_days: int = Field(5, ge=1, le=365)
    limit: int = Field(1000, ge=1, le=10000)

def create_app(controller: TradingController) -> FastAPI:
    """Erstellt die interne FastAPI-Anwendung auf Basis des TradingControllers."""
    app = FastAPI(
        title="Trading Server API",
        version=__version__,
        description="Interne REST-API für Steuerung, Monitoring und Flutter-Dashboard.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=controller.config.api.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def verify_token(
        credentials: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
    ) -> None:
        expected_secret = controller.config.secrets.api_token
        if expected_secret is None:
            return
        expected = expected_secret.get_secret_value()
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials, expected)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Ungültiger oder fehlender API-Token.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/health", tags=["System"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/v1/status", dependencies=[Depends(verify_token)], tags=["System"])
    async def get_status() -> dict[str, Any]:
        try:
            data = await controller.get_status()
            data["budget_rebalance_enabled"] = controller.budget_controller.enabled
            return data
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/account", dependencies=[Depends(verify_token)], tags=["Broker"])
    async def get_account() -> dict[str, Any]:
        try:
            return await controller.fetch_account()
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/clock", dependencies=[Depends(verify_token)], tags=["Broker"])
    async def get_clock() -> dict[str, Any]:
        try:
            return await controller.fetch_clock()
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/positions", dependencies=[Depends(verify_token)], tags=["Broker"])
    async def get_positions() -> list[dict[str, Any]]:
        try:
            positions = await controller.fetch_positions()
            return [p.model_dump() for p in positions]
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/orders", dependencies=[Depends(verify_token)], tags=["Orders"])
    async def get_orders(
        status_filter: Literal["open", "closed", "all"] = Query("open", alias="status"),
    ) -> list[dict[str, Any]]:
        try:
            orders = await controller.fetch_orders(status=status_filter)
            return [o.model_dump(mode="json") for o in orders]
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/orders", dependencies=[Depends(verify_token)], tags=["Orders"])
    async def create_manual_order(payload: ManualOrderRequest) -> dict[str, Any]:
        try:
            order = await controller.place_manual_order(
                symbol=payload.symbol.upper(),
                side=payload.side,
                qty=payload.qty,
            )
            return order.model_dump(mode="json")
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/strategies", dependencies=[Depends(verify_token)], tags=["Strategien"])
    def get_strategies() -> list[dict[str, Any]]:
        return controller.fetch_strategy_wallets()

    @app.patch(
        "/api/v1/strategies/{strategy_id}/budget",
        dependencies=[Depends(verify_token)],
        tags=["Strategien"],
    )
    def update_strategy_budget(strategy_id: str, payload: BudgetUpdateRequest) -> dict[str, Any]:
        try:
            return controller.update_strategy_budget(strategy_id, payload.budget)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch(
        "/api/v1/strategies/{strategy_id}/enabled",
        dependencies=[Depends(verify_token)],
        tags=["Strategien"],
    )
    def toggle_strategy(strategy_id: str, payload: StrategyToggleRequest) -> dict[str, Any]:
        try:
            return controller.toggle_strategy(strategy_id, payload.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/strategies/rebalance", dependencies=[Depends(verify_token)], tags=["Strategien"])
    def rebalance_strategies() -> dict[str, Any]:
        allocations = controller.rebalance_budgets()
        return {"rebalanced": allocations}

    @app.post("/api/v1/bot/halt", dependencies=[Depends(verify_token)], tags=["Steuerung"])
    async def halt_bot(payload: HaltRequest) -> dict[str, Any]:
        try:
            canceled_count = await controller.halt(reason=payload.reason)
            return {"halted": True, "reason": payload.reason, "canceled_orders": canceled_count}
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/bot/resume", dependencies=[Depends(verify_token)], tags=["Steuerung"])
    def resume_bot() -> dict[str, Any]:
        controller.resume()
        return {"halted": False}

    @app.get("/api/v1/events", dependencies=[Depends(verify_token)], tags=["Logs"])
    def get_events(limit: int = Query(30, ge=1, le=200)) -> list[dict[str, Any]]:
        return controller.fetch_events(limit=limit)

    @app.get("/api/v1/signals", dependencies=[Depends(verify_token)], tags=["Logs"])
    def get_signals(limit: int = Query(30, ge=1, le=200)) -> list[dict[str, Any]]:
        return controller.fetch_signals(limit=limit)

    @app.get("/api/v1/bars/stats", dependencies=[Depends(verify_token)], tags=["Marktdaten"])
    def get_bars_stats() -> list[dict[str, Any]]:
        return controller.fetch_bars_stats()

    @app.get("/api/v1/bars/{symbol}", dependencies=[Depends(verify_token)], tags=["Marktdaten"])
    def get_bars_for_symbol(
        symbol: str,
        limit: int = Query(100, ge=1, le=2000),
    ) -> list[dict[str, Any]]:
        return controller.fetch_recent_bars(symbol=symbol, limit=limit)

    @app.post("/api/v1/bars/backfill", dependencies=[Depends(verify_token)], tags=["Marktdaten"])
    async def trigger_bars_backfill(payload: BackfillRequest) -> dict[str, Any]:
        try:
            results = await controller.backfill_bars(
                symbols=payload.symbols,
                lookback_days=payload.lookback_days,
                limit=payload.limit,
            )
            return {"backfilled": results}
        except AlpacaApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return app