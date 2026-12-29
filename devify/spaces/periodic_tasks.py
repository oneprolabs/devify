from core.periodic_registry import TASK_REGISTRY


def register_periodic_tasks():
    TASK_REGISTRY.add(
        name="purge-desktop-config-uploads",
        task="spaces.tasks.purge_desktop_config_uploads",
        schedule=300.0,
    )
