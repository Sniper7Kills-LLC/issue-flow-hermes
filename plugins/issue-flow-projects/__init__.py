"""issue-flow-projects: a dashboard-only plugin (see dashboard/). Nothing is registered with the agent.

`plugin.yaml` and this file exist so that `hermes plugins enable issue-flow-projects` finds the
plugin: the dashboard serves a user plugin's tab and backend only while it is enabled.
"""


def register(ctx):
    return None
