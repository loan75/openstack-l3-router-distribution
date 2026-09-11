# Fallback values baked into the installed package.
#
# These are only used when the equivalent CLI option is not provided
# (--weights-file, --excluded-routers). Prefer the CLI options for anything
# deployment-specific: they let operators configure the tool without forking
# or patching this source file.

# UUIDs of routers that must never be moved, regardless of which agents they
# are hosted on. Merged with any UUIDs passed via --excluded-routers.
DEFAULT_EXCLUDED_ROUTERS: set[str] = set()
