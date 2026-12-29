import multiprocessing, time

def burn(duration):
    end = time.time() + duration
    x = 0
    while time.time() < end:
        for _ in range(1_000_000):
            x = (x * 1103515245 + 12345) % (2**31)

if __name__ == "__main__":
    n = multiprocessing.cpu_count()
    print(f"Burning CPU on {n} cores for 60s.")
    procs = [multiprocessing.Process(target=burn, args=(60,)) for _ in range(n)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    print("Done.")
