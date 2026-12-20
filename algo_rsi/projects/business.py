"""One public problem projection for review, freezing and model requests."""

from . import business_examples


def project(files, config):
    from algo_rsi.definition import definition_text

    if not isinstance(config.get("description"), str):
        return {}
    text = definition_text(config)
    fields = ("soft", "constraints", "interface", "restrictions")
    view = business_examples.lookup(files, config)
    if (
        not view
        and text["description"] == config["description"]
        and not any(k in config for k in fields)
    ):
        return {}
    # Never consume arbitrary source comments or evaluator text as instructions.
    # An explicit user edit takes precedence over a reviewed example caption.
    result = {"description": text["description"], "goal": config["goal"]} | view
    for key in fields:
        if key in config:
            result[key] = config[key]
        elif text.get(key):
            result[key] = text[key]
    return result


def prompt_config(config, record):
    if view := record.get("business"):
        return config | {"business": view}
    return config
