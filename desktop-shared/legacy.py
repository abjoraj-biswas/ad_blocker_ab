"""
legacy.py: names used by MyAdBlocker, the product's name before v1.1.0.

Snip recognises these so existing users lose nothing when they upgrade:
the hosts-file section and its backup, the settings/statistics folder, start
at login, a still-running old copy, and the old app bundle. This is the only
module that should mention the old name (apart from tests and the installer).
"""
OLD_NAME = "MyAdBlocker"

# hosts file
OLD_MARK_START = "# >>> MyAdBlocker START"
OLD_MARK_END = "# >>> MyAdBlocker END"
OLD_BACKUP_SUFFIX = ".myadblocker.bak"
OLD_HOSTS_ENV = "MYADBLOCKER_HOSTS"

# start at login
OLD_MAC_AGENT_LABEL = "com.myadblocker.app"
OLD_WIN_TASK = "MyAdBlocker"

# single instance
OLD_WIN_MUTEX = "Local\\MyAdBlocker.SingleInstance"

# the old app itself
OLD_MAC_APP = "MyAdBlocker.app"
