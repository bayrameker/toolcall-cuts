# Contributing

Start with a small synthetic example and the behavior you expect. Never post raw conversations, credentials, personal data or production tool payloads. If a case comes from another project, link the public issue and describe the relevant behavior in your own words.

For an adapter, prefer a short example that reads a local fixture. Keep provider SDKs optional. For a behavior change, add both a failing case and a nearby example that must still work. Preserve exit codes and keep payloads out of diagnostics.

Run the core checks from the repository root with Python 3.10 or later.

```sh
python3 -m unittest -v
```

By contributing, you agree to license your contributions under the same AGPL-3.0-only terms as this repository.
