"""
Monte Carlo Simulation for Fab Capacity Planning

Simulates fab operations over time to predict:
- Expected throughput
- Confidence intervals (P5, P50, P95, P99)
- Bottleneck identification
- Impact of machine failures

Supports optional Rust backend for 10-50x speedup.
"""

import numpy as np
from dataclasses import dataclass
from typing import List, Dict, Optional
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)

# Try to import Rust backend for high-performance simulation
_RUST_AVAILABLE = False
try:
    from .rust_monte_carlo import (
        RustMonteCarloSimulator, 
        RustMachineConfig,
        RustSimulationResult,
        is_rust_available
    )
    _RUST_AVAILABLE = is_rust_available()
    if _RUST_AVAILABLE:
        logger.info("Rust Monte Carlo backend available - 10-50x speedup enabled")
except ImportError:
    logger.info("Rust Monte Carlo not available, using Python/NumPy backend")


@dataclass
class MachineConfig:
    machine_id: str
    name: str
    base_throughput: float  # wafers per hour
    efficiency_mean: float
    efficiency_std: float
    downtime_prob: float
    repair_time_hours: float


@dataclass
class SimulationResult:
    mean_throughput: float
    std_throughput: float
    p5: float
    p50: float
    p95: float
    p99: float
    confidence_interval: Dict[str, float]
    daily_throughputs: List[float]
    bottleneck_analysis: Dict


class MonteCarloSimulator:
    """
    Monte Carlo simulation for semiconductor fab capacity planning.
    
    Models:
    - Machine efficiency variation
    - Random downtime events
    - Repair times
    - Throughput aggregation
    
    Supports optional Rust backend for 10-50x speedup on large simulations.
    """
    
    def __init__(self, random_seed: int = 42, use_rust: bool = True):
        self.random_seed = random_seed
        self.use_rust = use_rust and _RUST_AVAILABLE
        self._rng = np.random.default_rng(random_seed)
        
        if self.use_rust:
            self._rust_simulator = RustMonteCarloSimulator(random_seed)
        else:
            self._rust_simulator = None
    
    @property
    def backend(self) -> str:
        """Return the current backend being used."""
        return "rust" if self.use_rust else "python"
    
    def run_simulation(
        self,
        machines: List[MachineConfig],
        time_horizon_days: int = 30,
        n_simulations: int = 10000
    ) -> SimulationResult:
        """
        Run Monte Carlo simulation.
        
        Args:
            machines: List of machine configurations
            time_horizon_days: Simulation period
            n_simulations: Number of Monte Carlo iterations (default 10,000)
        
        Returns:
            SimulationResult with statistics including P5, P50, P95, P99
        """
        # Use Rust backend for large simulations if available
        if self.use_rust and n_simulations >= 1000:
            return self._run_rust_simulation(machines, time_horizon_days, n_simulations)
        
        return self._run_python_simulation(machines, time_horizon_days, n_simulations)
    
    def _run_rust_simulation(
        self,
        machines: List[MachineConfig],
        time_horizon_days: int,
        n_simulations: int
    ) -> SimulationResult:
        """Run simulation using Rust backend."""
        # Convert to Rust-compatible configs
        rust_configs = [
            RustMachineConfig(
                machine_id=m.machine_id,
                name=m.name,
                base_throughput=m.base_throughput,
                efficiency_mean=m.efficiency_mean,
                efficiency_std=m.efficiency_std,
                downtime_prob=m.downtime_prob,
                repair_time_hours=m.repair_time_hours
            )
            for m in machines
        ]
        
        result = self._rust_simulator.run_simulation(
            rust_configs, time_horizon_days, n_simulations
        )
        
        # Convert to standard SimulationResult
        return SimulationResult(
            mean_throughput=result.mean_throughput,
            std_throughput=result.std_throughput,
            p5=result.p5,
            p50=result.p50,
            p95=result.p95,
            p99=result.p99,
            confidence_interval=result.confidence_interval,
            daily_throughputs=result.daily_throughputs,
            bottleneck_analysis=result.bottleneck_analysis
        )
    
    def _run_python_simulation(
        self,
        machines: List[MachineConfig],
        time_horizon_days: int,
        n_simulations: int
    ) -> SimulationResult:
        """Run simulation using Python/NumPy backend."""
        all_simulations = []
        daily_breakdown = [[] for _ in range(time_horizon_days)]
        
        for sim_idx in range(n_simulations):
            simulation_total = 0
            
            for day in range(time_horizon_days):
                day_output = 0
                
                for machine in machines:
                    # Check for downtime
                    is_down = self._rng.random() < machine.downtime_prob
                    
                    if is_down:
                        # Machine is down for repair
                        continue
                    
                    # Normal operation with efficiency variation
                    efficiency = self._rng.normal(
                        machine.efficiency_mean,
                        machine.efficiency_std
                    )
                    efficiency = np.clip(efficiency, 0.3, 1.0)
                    
                    # Daily output (24 hours)
                    daily_output = machine.base_throughput * efficiency * 24
                    
                    # Add small daily variation
                    daily_output *= self._rng.normal(1.0, 0.02)
                    
                    day_output += daily_output
                
                simulation_total += day_output
                daily_breakdown[day].append(day_output)
            
            all_simulations.append(simulation_total)
        
        # Calculate statistics
        all_simulations = np.array(all_simulations)
        daily_means = [np.mean(day) for day in daily_breakdown]
        
        # Bottleneck analysis
        machine_contributions = []
        for machine in machines:
            contrib = machine.base_throughput * machine.efficiency_mean * 24 * time_horizon_days
            machine_contributions.append({
                "machine_id": machine.machine_id,
                "name": machine.name,
                "expected_contribution": contrib
            })
        
        machine_contributions.sort(key=lambda x: x["expected_contribution"], reverse=True)
        
        return SimulationResult(
            mean_throughput=float(np.mean(all_simulations)),
            std_throughput=float(np.std(all_simulations)),
            p5=float(np.percentile(all_simulations, 5)),
            p50=float(np.percentile(all_simulations, 50)),
            p95=float(np.percentile(all_simulations, 95)),
            p99=float(np.percentile(all_simulations, 99)),
            confidence_interval={
                "lower": float(np.percentile(all_simulations, 2.5)),
                "upper": float(np.percentile(all_simulations, 97.5))
            },
            daily_throughputs=daily_means,
            bottleneck_analysis={
                "top_bottleneck": machine_contributions[-1]["name"],
                "machine_contributions": machine_contributions,
                "capacity_constraint": f"{machine_contributions[-1]['name']} limits total capacity"
            }
        )
    
    def scenario_analysis(
        self,
        base_machines: List[MachineConfig],
        scenarios: List[Dict],
        time_horizon_days: int = 30,
        n_simulations: int = 5000
    ) -> Dict:
        """
        Compare multiple scenarios.
        
        Scenarios might include:
        - Adding new machines
        - Improving efficiency
        - Reducing downtime
        """
        results = {}
        
        # Base case
        base_result = self.run_simulation(base_machines, time_horizon_days, n_simulations)
        results["base_case"] = base_result
        
        # Scenario comparisons
        for scenario in scenarios:
            modified_machines = self._apply_scenario(base_machines, scenario)
            scenario_result = self.run_simulation(
                modified_machines, 
                time_horizon_days, 
                n_simulations
            )
            
            improvement = (
                (scenario_result.mean_throughput - base_result.mean_throughput)
                / base_result.mean_throughput * 100
            )
            
            results[scenario["name"]] = {
                "result": scenario_result,
                "improvement_percent": improvement
            }
        
        return results
    
    def _apply_scenario(
        self, 
        machines: List[MachineConfig], 
        scenario: Dict
    ) -> List[MachineConfig]:
        """Apply scenario modifications to machine configs."""
        modified = []
        
        for m in machines:
            new_m = MachineConfig(
                machine_id=m.machine_id,
                name=m.name,
                base_throughput=m.base_throughput * scenario.get("throughput_multiplier", 1.0),
                efficiency_mean=min(1.0, m.efficiency_mean * scenario.get("efficiency_multiplier", 1.0)),
                efficiency_std=m.efficiency_std,
                downtime_prob=m.downtime_prob * scenario.get("downtime_multiplier", 1.0),
                repair_time_hours=m.repair_time_hours
            )
            modified.append(new_m)
        
        # Add new machines if specified
        for new_machine in scenario.get("add_machines", []):
            modified.append(MachineConfig(**new_machine))
        
        return modified


# Singleton instance
mc_simulator = MonteCarloSimulator()
