from process_arpae_retriever import parse_event
from process_arpae_retriever import run_arpae_retriever as main_function


def lambda_handler(event, context):
    """
    lambda_handler - lambda function
    """
    kwargs = parse_event(event, main_function)

    res = main_function(**kwargs)

    return {
        "statusCode": 200,
        "body": {
            "result": res
        }
    }


if __name__ == "__main__":
    event = {
        "variable_codes": ["B13011"],
        "time_range": ["2025-03-18T09:00:00", "2025-03-18T14:00:00"],
        "out_format": "geojson",
        "debug": "false"
    }

    kwargs = parse_event(event, main_function)
    res = main_function(**kwargs)
    print(res)
