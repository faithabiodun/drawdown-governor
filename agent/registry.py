"""On-chain registration to the competition contract via the BNB AI Agent SDK.

Registration AFTER the window opens is rejected. Do this early and verify on bsctrace.

TODO(live-docs): wire the actual BNB AI Agent SDK call that registers the agent
wallet to the contest contract. The function below is the single entry point the
pre-window checklist runs; fill in the SDK specifics once confirmed.
"""
from __future__ import annotations


def register_agent_wallet(
    wallet_address: str,
    registry_contract: str,
    chain_id: int = 56,
) -> str:
    """Register `wallet_address` to `registry_contract` on BSC.

    Returns the registration transaction hash. Verify it on bsctrace before June 22.
    """
    raise NotImplementedError(
        "Wire BNB AI Agent SDK registration here. "
        "Confirm method name, ABI, and signer wiring against live docs, "
        f"then submit to {registry_contract} on chain {chain_id} for {wallet_address}."
    )


def is_registered(wallet_address: str, registry_contract: str, chain_id: int = 56) -> bool:
    """Read-only check that the wallet is registered. Use to verify before the window."""
    raise NotImplementedError("Wire a read call against the registry contract here.")
