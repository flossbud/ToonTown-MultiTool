from dataclasses import dataclass, field

@dataclass
class AccountCredential:
    id: str
    label: str = ""
    username: str = ""
    password: str = field(default="", repr=False)
    game: str = "ttr"
    launcher_token: str = field(default="", repr=False)   # CC-only; populated by get_accounts*

    @classmethod
    def from_dict(cls, data: dict, password: str = "") -> 'AccountCredential':
        return cls(
            id=data.get("id", ""),
            label=data.get("label", ""),
            username=data.get("username", ""),
            password=password,
            game=data.get("game", "ttr"),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "username": self.username,
            "game": self.game,
        }
