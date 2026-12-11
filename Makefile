PY ?= python

.PHONY: setup run test eval samples docker
setup:
	$(PY) -m pip install -r requirements-dev.txt

run:
	streamlit run app.py

test:
	$(PY) -m pytest -q

eval:
	$(PY) -m evals.run

samples:
	$(PY) scripts/make_samples.py

docker:
	docker build -t invoice-flow . && docker run --rm -p 8501:8501 --env-file .env.example invoice-flow
