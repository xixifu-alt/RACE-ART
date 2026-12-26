"""Knowledge base manager - manages testing experience and tested features"""
import os
import json
from typing import List, Dict, Set, Any
from collections import defaultdict


class KnowledgeManager:
    """Knowledge base manager
    
    Responsibilities:
    1. Store tested SQL feature combinations
    2. Prevent duplicate testing of same feature combinations
    3. Record testing history and success rate
    """
    
    def __init__(self, output_folder: str, dbms_type: str):
        """Initialize knowledge base manager
        
        Args:
            output_folder: Output folder
            dbms_type: DBMS type
        """
        self.output_folder = output_folder
        self.dbms_type = dbms_type
        
        # Ensure output folder exists
        os.makedirs(output_folder, exist_ok=True)
        
        # Knowledge base file path (saved in current run's output directory)
        self.knowledge_file = os.path.join(output_folder, f"knowledge_{dbms_type}.json")
        
        # Error experience file path is kept inside the current run directory so each run starts fresh.
        self.error_experience_file = os.path.join(output_folder, f"error_experience_{dbms_type}.json")
        
        # Set of tested feature combinations
        self.tested_features: Set[str] = set()
        
        # Feature testing statistics
        self.feature_stats: Dict[str, Dict[str, int]] = defaultdict(
            lambda: {"total": 0, "success": 0, "error": 0}
        )
        
        # Successful SQL examples
        self.success_examples: Dict[str, List[str]] = defaultdict(list)
        
        # Error information records
        self.error_history: List[Dict[str, str]] = []  # {"error": "...", "sql": "..."}
        self.error_stats: Dict[str, int] = defaultdict(int)  # Error type statistics
        
        # Load existing knowledge base
        self.load_knowledge()
        self.load_error_experience()
    
    def load_knowledge(self):
        """Load knowledge base from file"""
        if os.path.exists(self.knowledge_file):
            try:
                with open(self.knowledge_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.tested_features = set(data.get("tested_features", []))
                    self.feature_stats = defaultdict(
                        lambda: {"total": 0, "success": 0, "error": 0},
                        data.get("feature_stats", {})
                    )
                    self.success_examples = defaultdict(list, data.get("success_examples", {}))
            except Exception as e:
                print(f"Failed to load knowledge base: {e}")
    
    def load_error_experience(self):
        """Load error experience from file"""
        print(f"📂 Error experience file path: {self.error_experience_file}")
        
        if os.path.exists(self.error_experience_file):
            try:
                with open(self.error_experience_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.error_history = data.get("error_history", [])
                    # Rebuild error_stats
                    self.error_stats = defaultdict(int)
                    for error_type, count in data.get("error_stats", {}).items():
                        self.error_stats[error_type] = count
                print(f"✓ Successfully loaded error experience: {len(self.error_history)} historical records, {len(self.error_stats)} error types")
                if self.error_stats:
                    print(f"  Top 3 common errors:")
                    for i, (error, count) in enumerate(sorted(self.error_stats.items(), key=lambda x: x[1], reverse=True)[:3], 1):
                        print(f"    {i}. [{count} times] {error[:80]}")
            except Exception as e:
                print(f"❌ Failed to load error experience: {e}")
        else:
            print(f"✓ Error experience file does not exist, will create new file")
    
    def save_knowledge(self):
        """Save knowledge base to file"""
        data = {
            "tested_features": list(self.tested_features),
            "feature_stats": dict(self.feature_stats),
            "success_examples": dict(self.success_examples)
        }
        
        with open(self.knowledge_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    
    def save_error_experience(self):
        """Save error experience to file"""
        data = {
            "error_history": self.error_history,
            "error_stats": dict(self.error_stats)
        }
        
        try:
            with open(self.error_experience_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            # Changed to silent save, not shown in main log
            # print(f"✓ Error experience saved: {len(self.error_history)} records → {self.error_experience_file}")
        except Exception as e:
            print(f"❌ Failed to save error experience: {e}")
    
    def feature_combination_key(self, features: List[str]) -> str:
        """Generate unique key for feature combination
        
        Args:
            features: Feature list
            
        Returns:
            Feature combination key
        """
        # Sort then join, ensuring order-independent
        return "|".join(sorted(features))
    
    def is_tested(self, features: List[str]) -> bool:
        """Check if feature combination has been tested
        
        Args:
            features: Feature list
            
        Returns:
            Whether it has been tested
        """
        key = self.feature_combination_key(features)
        return key in self.tested_features
    
    def mark_tested(self, features: List[str], success: bool = False, sql: str = None):
        """Mark feature combination as tested
        
        Args:
            features: Feature list
            success: Whether successful
            sql: SQL statement (if successful)
        """
        key = self.feature_combination_key(features)
        self.tested_features.add(key)
        
        # Update statistics
        self.feature_stats[key]["total"] += 1
        if success:
            self.feature_stats[key]["success"] += 1
            if sql and len(self.success_examples[key]) < 5:  # Save at most 5 examples
                self.success_examples[key].append(sql)
        
        # Periodically save
        if len(self.tested_features) % 100 == 0:
            self.save_knowledge()
    
    def get_success_rate(self, features: List[str]) -> float:
        """Get success rate of feature combination
        
        Args:
            features: Feature list
            
        Returns:
            Success rate (0-1)
        """
        key = self.feature_combination_key(features)
        stats = self.feature_stats.get(key)
        if not stats or stats["total"] == 0:
            return 0.0
        return stats["success"] / stats["total"]
    
    def get_untested_features(self, all_features: List[str], k: int = 3, max_check: int = 10000) -> List[List[str]]:
        """Get untested feature combinations
        
        Args:
            all_features: List of all available features
            k: Number of features in combination
            max_check: Maximum number of combinations to check (avoid combinatorial explosion)
            
        Returns:
            List of untested feature combinations
        """
        from itertools import combinations
        import random
        
        # Calculate total number of combinations
        from math import comb
        total_combos = comb(len(all_features), k)
        
        untested = []
        
        # If combination count too large, random sampling
        if total_combos > max_check:
            # Random sampling strategy: generate random combinations
            checked = 0
            while checked < max_check and len(untested) < 1000:  # Return at most 1000
                # Randomly select k features
                combo = random.sample(all_features, k)
                if not self.is_tested(combo):
                    untested.append(combo)
                checked += 1
        else:
            # Combination count not too large, iterate all combinations
            for combo in combinations(all_features, k):
                if not self.is_tested(list(combo)):
                    untested.append(list(combo))
        
        return untested
    
    def add_error(self, error_msg: str, sql: str = None):
        """Record error information
        
        Args:
            error_msg: Error message
            sql: Erroneous SQL (optional)
        """
        # Extract error type (first line is usually error type)
        error_type = error_msg.split('\n')[0].strip()
        
        # Record error
        self.error_history.append({
            "error": error_type,
            "sql": sql[:100] if sql else None  # Only save first 100 characters
        })
        
        # Count error types
        self.error_stats[error_type] += 1
        
        # Only keep recent 100 errors
        if len(self.error_history) > 100:
            self.error_history = self.error_history[-100:]
        
        # Save every 10 errors
        if len(self.error_history) % 10 == 0:
            self.save_error_experience()
    
    def get_common_errors(self, min_count: int = 8) -> List[str]:
        """Get error types that exceed threshold
        
        Args:
            min_count: Minimum occurrence threshold (only errors strictly greater than this threshold will be returned)
            
        Returns:
            List of error messages (sorted by occurrence count from high to low)
        """
        if not self.error_stats:
            return []
        
        # Filter errors with occurrence count greater than threshold
        filtered = [
            (error, count)
            for error, count in self.error_stats.items()
            if count > min_count
        ]
        
        if not filtered:
            return []
        
        # Sort by occurrence count
        filtered.sort(key=lambda x: x[1], reverse=True)
        
        return [error for error, _ in filtered]
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get knowledge base statistics
        
        Returns:
            Statistics dictionary
        """
        total_tested = len(self.tested_features)
        total_success = sum(stats["success"] for stats in self.feature_stats.values())
        total_tests = sum(stats["total"] for stats in self.feature_stats.values())
        
        return {
            "total_feature_combinations": total_tested,
            "total_tests": total_tests,
            "total_successes": total_success,
            "overall_success_rate": total_success / total_tests if total_tests > 0 else 0.0,
            "total_errors": len(self.error_history),
            "unique_error_types": len(self.error_stats)
        }
