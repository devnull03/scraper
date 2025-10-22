
def main(link: str):
    pass


if __name__ == "__main__":
    import sys

    link = None

    if len(sys.argv) > 1:
        link = sys.argv[1]
        print(f"Page link: {link}")

    if not link:
        print("No webpage link provided")
        sys.exit()

    main(link)
