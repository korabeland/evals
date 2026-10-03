from abc import ABC,abstractmethod
class Journal(ABC):
    @abstractmethod
    def append(self,event):pass
    @abstractmethod
    def read(self,after=0):pass
    @abstractmethod
    def checkpoint(self,through):pass
