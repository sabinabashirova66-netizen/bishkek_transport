"""Choose a dispatcher action from public recommendations."""

from apps.api.schemas import Policy, Recommendation


class PolicyExecutor:
    @staticmethod
    def choose(policy: Policy, items: list[Recommendation]) -> tuple[Recommendation | None, str]:
        kinds = {
            Policy.FIXED: (),
            Policy.HEADWAY: ("HOLD",),
            Policy.CAPACITY_AWARE: ("DISPATCH_RESERVE", "HOLD"),
        }[policy]
        if not kinds:
            return None, "FIXED сохраняет расписание без вмешательства"
        options: dict[str, Recommendation] = {item.kind: item for item in items if item.status != "decided"}
        for kind in kinds:
            item = options.get(kind)
            if item and item.status == "available":
                return item, item.reason
        reasons = [f"{kind}: {item.unavailable_reason}" for kind in kinds
                   if (item := options.get(kind)) and item.unavailable_reason]
        return None, "; ".join(reasons) or "Нет доступного действия для этой политики"
