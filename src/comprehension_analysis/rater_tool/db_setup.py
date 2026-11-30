"""Set up the hosted tool's label database on Aurora DSQL, once (#107): `uv run
rater-tool-db-setup ENDPOINT --app-role-arn ARN`, with AWS credentials that may connect to the
cluster as its admin. ARN is the Lambda function's IAM role (the stack's `FunctionRoleArn`).

It creates the label tables, one schema change per transaction as DSQL requires; a database
role for the tool, `rater_tool_app`; maps the function's IAM role to it; and lets that role
read and write the tables, nothing more (it can't drop or change them). The admin owns the
tables, so whoever exports labels or runs `rater-tool-check-db` connects as admin. Running it
again changes nothing that's there already.
"""

from __future__ import annotations

import argparse
import re

from comprehension_analysis.rater_tool.database import APP_USER, DSQLEngine
from comprehension_analysis.rater_tool.labels import TABLES, LabelStore

ROLE_ARN = re.compile(r"^arn:aws[a-z-]*:iam::\d{12}:role/[\w+=,.@/-]{1,512}$")


def table_names() -> list[str]:
    return [statement.split()[5] for statement in TABLES]  # CREATE TABLE IF NOT EXISTS name


def statements(role_arn: str | None) -> list[str]:
    """The role and its grants, in order. `role_arn` None leaves out the IAM mapping (plain
    PostgreSQL has none)."""
    if role_arn is not None and not ROLE_ARN.match(role_arn):
        raise ValueError(f"{role_arn!r} isn't an IAM role ARN")
    out = [f"CREATE ROLE {APP_USER} WITH LOGIN"]
    if role_arn is not None:
        out.append(f"AWS IAM GRANT {APP_USER} TO '{role_arn}'")
    # Nothing on the schema itself: every role may use `public`, and DSQL refuses grants on it
    # ("feature not supported on system entity").
    out += [
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_USER}" for table in table_names()
    ]
    return out


def apply(db, steps: list[str]) -> list[str]:
    """Run each step in its own transaction (`db` in autocommit). Returns what happened."""
    done = []
    for step in steps:
        try:
            db.execute(step)
            done.append(f"done: {step}")
        except Exception as error:
            duplicate = getattr(error, "sqlstate", None) == "42710"  # duplicate_object
            if not duplicate and "already" not in str(error).lower():
                raise
            done.append(f"already there: {step}")
    return done


def setup(endpoint: str, role_arn: str, region: str | None = None) -> list[str]:
    engine = DSQLEngine(endpoint, region=region, user="admin")
    engine.create = True
    LabelStore(engine)  # the tables, created if missing
    db = engine._new()
    try:
        db.autocommit = True
        return apply(db, statements(role_arn))
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create the hosted rater tool's tables and database role on Aurora DSQL."
    )
    parser.add_argument("endpoint", help="the cluster's endpoint, ID.dsql.REGION.on.aws")
    parser.add_argument("--app-role-arn", required=True, help="the Lambda function's IAM role")
    parser.add_argument("--region", help="the cluster's region (default: from the endpoint)")
    args = parser.parse_args()
    endpoint = args.endpoint.removeprefix("dsql://")
    try:
        for line in setup(endpoint, args.app_role_arn, args.region):
            print(line)
    except ValueError as error:
        parser.error(str(error))
    print(f"The label database is ready; the tool connects as {APP_USER}.")


if __name__ == "__main__":
    main()
