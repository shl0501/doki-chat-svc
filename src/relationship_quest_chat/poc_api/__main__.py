def main() -> None:
    import uvicorn

    uvicorn.run(
        "relationship_quest_chat.poc_api.app:app",
        host="127.0.0.1",
        port=8010,
        reload=False,
    )


if __name__ == "__main__":
    main()
