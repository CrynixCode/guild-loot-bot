"""Certains hébergeurs lancent "main.py" par défaut : ce fichier lance simplement bot.py."""
import runpy

runpy.run_path("bot.py", run_name="__main__")
