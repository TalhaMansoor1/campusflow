.PHONY: test demo serve coverage compile
test:
	python3 -m unittest discover -s tests -v
demo:
	python3 -m campusflow demo
serve:
	python3 -m campusflow serve --seed --port 8000
compile:
	python3 -m compileall -q campusflow tests
coverage:
	python3 -m trace --count --missing --coverdir=/tmp/campusflow-cover run_tests.py
