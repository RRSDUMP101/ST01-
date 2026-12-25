import sys

if "--apply-update" in sys.argv[1:-1]:  # the new version putting itself in the place of the old one: no window, no Qt
    from partlist_studio.core import updater

    sys.exit(updater.apply(sys.argv[sys.argv.index("--apply-update") + 1]))

from partlist_studio.app import main  # noqa: E402

sys.exit(main())
