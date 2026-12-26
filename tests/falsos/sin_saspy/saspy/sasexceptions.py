class SASIOConnectionTerminated(Exception):
    def __str__(self):
        return "No SAS process attached. SAS process has terminated unexpectedly."
