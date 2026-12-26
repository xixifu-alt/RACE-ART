"""Configuration file loader"""
import yaml
from typing import Dict, Any


def load_config(config_path: str) -> Dict[str, Any]:
    """Load configuration from YAML file
    
    Args:
        config_path: Configuration file path
        
    Returns:
        Configuration dictionary
    """
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    return config


def validate_config(config: Dict[str, Any]) -> bool:
    """Validate configuration validity
    
    Args:
        config: Configuration dictionary
        
    Returns:
        Whether configuration is valid
    """
    required_keys = ["fuzzing", "target", "llm"]
    
    for key in required_keys:
        if key not in config:
            raise ValueError(f"Configuration missing required key: {key}")
    
    # Validate fuzzing configuration
    fuzzing_required = ["num_iterations", "output_folder"]
    for key in fuzzing_required:
        if key not in config["fuzzing"]:
            raise ValueError(f"Fuzzing configuration missing required key: {key}")
    
    # Validate target configuration
    target_required = ["dbms_type"]
    for key in target_required:
        if key not in config["target"]:
            raise ValueError(f"Target configuration missing required key: {key}")
    
    return True

