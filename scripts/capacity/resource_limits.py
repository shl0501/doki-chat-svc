"""Evaluate declared resource ceilings without defaulting absent observations to zero."""


def check_resources(samples, expected_processes, profile):
    errors = []
    peaks = {
        "rss_kib": {},
        "fleet_rss_kib": 0,
        "db_connections": 0,
        "outstanding_credits": 0,
        "max_member_outstanding": 0,
    }
    if not samples:
        errors.append("no resource samples")
    for index, row in enumerate(samples):
        try:
            if set(row["processes"]) != set(expected_processes):
                raise ValueError("process inventory differs")
            total = 0
            for role, process in row["processes"].items():
                rss = process["rss_kib"]
                total += rss
                peaks["rss_kib"][role] = max(peaks["rss_kib"].get(role, 0), rss)
                if rss > profile["process_rss_mib"] * 1024:
                    raise ValueError("process memory exceeds ceiling")
            peaks["fleet_rss_kib"] = max(peaks["fleet_rss_kib"], total)
            if total > profile["fleet_rss_mib"] * 1024:
                raise ValueError("fleet memory exceeds ceiling")
            db = row["database"]
            connections = sum(
                item["count"] for role in ("api", "chat") for item in db[role]["database_activity"]
            )
            peaks["db_connections"] = max(peaks["db_connections"], connections)
            if connections > profile["db_connection_budget"]:
                raise ValueError("DB connection ceiling exceeded")
            for counter, limit in [
                ("outstanding_credits", "global_limit"),
                ("max_member_outstanding", "member_limit"),
            ]:
                value = db["chat"]["counts"][counter]
                peaks[counter] = max(peaks[counter], value)
                if value > profile[limit]:
                    raise ValueError(f"{counter} ceiling exceeded")
        except (KeyError, TypeError, ValueError) as exc:
            errors.append({"sample": index, "error": str(exc)})
    return {
        "ok": not errors,
        "errors": errors,
        "peaks": peaks,
        "scope": "sampled owned Python processes and both PG databases; excludes Docker VM RSS",
    }
