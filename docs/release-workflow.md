# Release workflow

Two loops, deliberately separate.

## Fast loop — daily fixes

```text
edit critical files
-> scripts/dev_refresh.ps1 -Restart
-> browser / Playwright / error-test
-> commit
```

This loop never builds the 1.5 GB installer. It updates the running install and
the frontend mirror only.

`scripts/smoke_gate.ps1` is the pre-commit floor:

```text
py_compile
source/mirror gate
optional Vitest (-WithFrontend)
```

## Release loop — only when shipping

Run only after:

```text
working tree is clean
the relevant error-test report passed
version identity is agreed
```

Then:

```text
build frontend
-> build payload excluding optional MinerU
-> self-test + CRC + entry-policy
-> empty-directory install
-> prepare_install.py 12/12
-> regenerate PACKAGE-STATUS.json and SHA256SUMS.txt
-> rebuild outer ZIP
```

A release artifact is not evidence that the running install changed; verify the
served bundle separately.

## Versioning

- A behavior fix can ship in the running install without a new installer.
- An installer rebuild is a release event: bump identity, rebuild, clean-install.
- Do not present a previous installer as containing the current fix.
