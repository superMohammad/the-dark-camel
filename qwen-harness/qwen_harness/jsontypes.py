type Json = None | bool | int | float | str | list["Json"] | dict[str, "Json"]
type JsonObject = dict[str, Json]
