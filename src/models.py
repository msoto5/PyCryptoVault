
import uuid

class ContainerNotFoundError(Exception):
    """Raised when no container matches the given name or ID."""

    def __init__(self, search):
        super().__init__(f"Container '{search}' not found.")

class InvalidContainerNameError(Exception):
    """Raised when a container name is empty or has control characters."""

    def __init__(self):
        super().__init__(
            "Container names cannot be empty or contain control characters.")

class InvalidSecretNameError(Exception):
    """Raised when a secret name is empty or has control characters."""

    def __init__(self):
        super().__init__(
            "Secret names cannot be empty or contain control characters.")

class SecretNotFoundError(Exception):
    """Raised when a secret is no longer in the container."""

    def __init__(self):
        super().__init__("The secret has been changed or deleted meanwhile.")

class Secret:
    """Represents a secret stored in a container.

    Attributes:
        name (str): The name of the secret.
        data (str): The data of the secret.
    """
    def __init__(self, name, data):
        self.name = name
        self.data = data
    
    def __str__(self):
        return f"{self.name}: {self.data}"
    
    def to_dict(self):
        return {
            "name": self.name,
            "data": self.data
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "Secret":
        secret = cls(
            name=data["name"],
            data=data["data"]
        )
        return secret

class ContainerInfo:
    """Represents information about a container.

    Attributes:
        id (str): The unique identifier of the container.
        name (str): The name of the container.
        key (bytes): The encryption key for the container.
    """
    def __init__(self, name, key, id:str =None):
        if id is None:
            id = str(uuid.uuid4())
        self.id = id
        self.name = name
        self.key = key

    def __str__(self):
        return f"Container ({self.id}) {self.name}"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "key": self.key.hex()
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ContainerInfo":
        container = cls(
            id=data["id"],
            name=data["name"],
            key=bytes.fromhex(data["key"])
        )
        return container
    
class ContainerManager:
    """Manages multiple containers.

    Attributes:
        containers (dict): A dictionary mapping container IDs to ContainerInfo objects.
        name_index (dict): A dictionary mapping container names to container IDs.
    """
    def __init__(self):
        self.containers: dict[str, ContainerInfo] = {}  # id -> ContainerInfo
        self.name_index: dict[str, str] = {}  # name -> id

    def __str__(self):
        return f"ContainerManager:"\
                f"\n- Containers: {self.containers}"\
                f"\n- Name_index: {self.name_index}"
            
    def to_dict(self):
        return {
            "containers": [container.to_dict()
                           for container in self.containers.values()],
        }
    
    @classmethod
    def from_dict(cls, data: dict):
        vault = cls()
        for container_data in data.get("containers", []):
            container = ContainerInfo.from_dict(container_data)
            vault.containers[container.id] = container
            vault.name_index[container.name] = container.id
        return vault

    def add_new_container(self, container: ContainerInfo):
        """Adds a new container to the manager.

        Args:
            container (ContainerInfo): The container to add.

        Raises:
            InvalidContainerNameError: If the name is not valid.
            Exception: If a container with the same ID already exists.
        """
        # Control characters could alter the terminal when listing containers
        if not container.name.strip() or not container.name.isprintable():
            raise InvalidContainerNameError()
        if container.id in self.containers:
            raise Exception(f"Container id {container.id} already exists")
        
        while container.name in self.name_index:
            container.name += '_2'

        self.containers[container.id] = container
        self.name_index[container.name] = container.id
    
    def delete_container(self, c_id):
        """Deletes a container from the manager.

        Args:
            c_id (str): The ID of the container to delete.

        Returns:
            ContainerInfo: The deleted container information.

        Raises:
            ContainerNotFoundError: If the container is not found.
        """
        c_info = self.get_container(c_id)
        self.containers.pop(c_info.id, None)
        self.name_index.pop(c_info.name, None)
        return c_info

    def get_container(self, c_id):
        """Returns the container with the given ID.

        Raises:
            ContainerNotFoundError: If the container is not found.
        """
        if c_id not in self.containers:
            raise ContainerNotFoundError(c_id)
        return self.containers[c_id]

    def list_containers(self):
        """Lists all containers managed by the manager.

        Returns:
            list: A list of ContainerInfo objects.
        """
        return list(self.containers.values())
    
    def list_container_search(self, search):
        """Searches for a container by ID or, if there is none, by name.

        Args:
            search (str): The ID or name of the container to search for. A name
                can be the ID of another container, which has priority.

        Returns:
            ContainerInfo: The found container information.

        Raises:
            ContainerNotFoundError: If the container is not found.
        """
        if search in self.containers:
            return self.containers[search]
        return self.get_container(self.name_index.get(search, search))
