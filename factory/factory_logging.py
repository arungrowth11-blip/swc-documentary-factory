"""Small UTF-8 logger for readable or JSON-lines factory logs."""

import json
from datetime import datetime
from pathlib import Path


class FactoryLogger:
    LEVELS = {"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}

    def __init__(self, logfile, log_format="text", verbose=False, run_id=None):
        self.logfile = Path(logfile)
        self.log_format = log_format
        self.verbose = verbose
        self.run_id = run_id
        self.logfile.parent.mkdir(parents=True, exist_ok=True)

    def log(self, stage, level, message):
        if level not in self.LEVELS:
            raise ValueError(f"Unsupported log level: {level}")
        if level == "DEBUG" and not self.verbose:
            return

        now = datetime.now()
        timestamp = now.strftime("%H:%M:%S")
        if self.log_format == "json":
            line = json.dumps(
                {
                    "timestamp": now.isoformat(timespec="seconds"),
                    "run_id": self.run_id,
                    "stage": str(stage),
                    "level": level,
                    "message": str(message),
                },
                ensure_ascii=False,
            )
        else:
            line = f"[{timestamp}] [{self.run_id or '-'}] [{stage}] [{level}] {message}"

        print(line, flush=True)
        with self.logfile.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")
