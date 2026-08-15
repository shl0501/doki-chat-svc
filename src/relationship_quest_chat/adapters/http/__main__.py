def main() -> None:
    import argparse

    import uvicorn

    from relationship_quest_chat.config import RuntimeSettings

    parser = argparse.ArgumentParser(description="Run the Relationship Quest chat API.")
    parser.parse_args()

    # Parse/validate only after argparse option selection, keeping
    # module import and `--help` free of database/provider side effects.
    settings = RuntimeSettings.from_env()
    settings.validate_api()

    uvicorn.run(
        "relationship_quest_chat.adapters.http.app:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )


if __name__ == "__main__":
    main()
