import os

from shisha import backup, create_app, mail

app = create_app()
mail.start(app.config["DB_PATH"])
backup.start(app.config["DATA_DIR"])

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
