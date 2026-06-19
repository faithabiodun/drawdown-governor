"""On-chain registration via the BNB AI Agent SDK (`pip install bnbagent`).

Mints an ERC-8004 agent identity for the agent wallet and registers it. Do this
EARLY and verify on bsctrace — registration after the window opens is rejected.

Secrets come from env (PRIVATE_KEY, WALLET_PASSWORD); never commit them. Run via
`python -m agent.registry` or the pre-window checklist.

VERIFY-WITH-DOCS: confirm the network key the contest expects ("bsc" mainnet vs
"bsc-testnet") and whether the competition contract address is the standard ERC-8004
registry the SDK targets or a custom one that needs an explicit address argument.
"""
from __future__ import annotations

import os


def register_agent_wallet(
    name: str,
    description: str,
    status_endpoint: str,
    network: str = "bsc",
) -> dict:
    """Register the agent wallet on-chain. Returns {'agentId', 'transactionHash'}.

    Reads PRIVATE_KEY and WALLET_PASSWORD from the environment.
    """
    from bnbagent import AgentEndpoint, ERC8004Agent, EVMWalletProvider  # type: ignore

    wallet = EVMWalletProvider(
        password=os.environ["WALLET_PASSWORD"],
        private_key=os.environ["PRIVATE_KEY"],
    )
    sdk = ERC8004Agent(network=network, wallet_provider=wallet)
    agent_uri = sdk.generate_agent_uri(
        name=name,
        description=description,
        endpoints=[AgentEndpoint(name="status", endpoint=status_endpoint, version="0.1.0")],
    )
    result = sdk.register_agent(agent_uri=agent_uri)
    return {"agentId": result["agentId"], "transactionHash": result["transactionHash"]}


def main() -> None:
    import yaml
    from dotenv import load_dotenv

    load_dotenv()
    with open(os.getenv("DG_CONFIG", "config.yaml")) as f:
        cfg = yaml.safe_load(f)
    host = cfg["infra"]["dashboard_host"]
    port = cfg["infra"]["dashboard_port"]
    res = register_agent_wallet(
        name="drawdown-governor",
        description="Drawdown-capped autonomous BSC trading agent",
        status_endpoint=f"http://{host}:{port}/api/state",
        network="bsc",
    )
    print(f"Registered. agentId={res['agentId']} tx={res['transactionHash']}")
    print(f"Verify on bsctrace: https://bsctrace.com/tx/{res['transactionHash']}")
    print(f"Competition contract to confirm registration against: "
          f"{cfg['contest']['registry_contract']}")


if __name__ == "__main__":
    main()
