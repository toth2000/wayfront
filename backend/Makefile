# Called by `sam build` (BuildMethod: makefile). Packages only the runtime code: no tests,
# fixtures, scripts or dev dependencies. Wheels are fetched for Lambda's arm64 / CPython 3.12
# whatever machine runs the build, so no Docker is needed.

PIP_TARGET_FLAGS = --platform manylinux2014_aarch64 --only-binary=:all: \
	--python-version 3.12 --implementation cp

build-WayfrontFunction:
	python3 -m pip install --quiet --no-compile -r requirements.txt $(PIP_TARGET_FLAGS) \
		--target "$(ARTIFACTS_DIR)"
	cp -R config routing "$(ARTIFACTS_DIR)/"
	rm -rf "$(ARTIFACTS_DIR)/routing/tests" "$(ARTIFACTS_DIR)/bin"
	find "$(ARTIFACTS_DIR)" -name "__pycache__" -type d -prune -exec rm -rf {} +
	# Translation catalogs: the API answers in English only (USE_I18N is off).
	find "$(ARTIFACTS_DIR)" \( -name "*.mo" -o -name "*.po" \) -delete

.PHONY: build-WayfrontFunction
