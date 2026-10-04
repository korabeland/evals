from dataclasses import dataclass
@dataclass(frozen=True)
class Offering:
    name: str
    price_cents: int
    def __post_init__(self):
        if not self.name or not isinstance(self.price_cents,int) or isinstance(self.price_cents,bool) or self.price_cents<0: raise ValueError("invalid product")
