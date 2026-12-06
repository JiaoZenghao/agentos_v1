"""Provision an issuer subject's workspace membership using an operator database role."""

import argparse

from .platform_core import Membership, SessionLocal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("subject", "tenant", "workspace"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--role", choices=("admin", "member", "reviewer"), required=True)
    args = parser.parse_args()
    with SessionLocal.begin() as session:
        existing = session.get(Membership, (args.subject, args.workspace))
        if existing and existing.tenant_id != args.tenant:
            parser.error("The subject already has a membership in another tenant with this workspace ID")
        session.merge(
            Membership(
                subject=args.subject, workspace_id=args.workspace, tenant_id=args.tenant, role=args.role
            )
        )


if __name__ == "__main__":
    main()
