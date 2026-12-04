from rest_framework.response import Response
from rest_framework.views import APIView

from . import workflow


class WorkflowView(APIView):
    """The configured statuses and transitions, so clients can label and
    filter by status without hard-coding the list. Served from memory."""

    def get(self, request):
        rules = workflow.current()
        return Response(
            {
                "statuses": [
                    {"code": status.code, "label": status.label}
                    for status in rules.statuses
                ],
                "transitions": [
                    {
                        "action": transition.action,
                        "label": transition.label,
                        "source": transition.source,
                        "target": transition.target,
                    }
                    for transition in rules.transitions
                ],
            }
        )
