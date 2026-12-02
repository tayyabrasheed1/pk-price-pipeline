# Windows users without make: run the commands after each target by hand.
PY ?= .venv/bin/python

install:
	python -m venv .venv && $(PY) -m pip install -e ".[dev]"

pipeline:
	$(PY) scripts/run_all.py

dashboard:
	$(PY) -m streamlit run app/dashboard.py

test:
	$(PY) -m pytest -q
