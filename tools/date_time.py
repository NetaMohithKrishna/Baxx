from datetime import datetime


def get_time():
    return datetime.now().strftime("%I:%M:%S %p")


def get_date():
    return datetime.now().strftime("%A, %d %B %Y")


def get_datetime():
    return datetime.now().strftime(
        "%A, %d %B %Y, %I:%M:%S %p"
    )


def test_date_time():

    print("===== DATE/TIME TEST =====")
    print("Time     :", get_time())
    print("Date     :", get_date())
    print("DateTime :", get_datetime())


if __name__ == "__main__":
    test_date_time()
