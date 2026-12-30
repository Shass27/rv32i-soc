# RISC-V 32I SoC Makefile

# Tools
IVERILOG = iverilog
VVP = vvp

# Directories
SRC_DIR = hardware/src/core
INC_DIR = hardware/src/include
BUS_DIR = hardware/src/bus
TB_DIR = hardware/test_bench
BUILD_DIR = build

IFLAGS = -I $(INC_DIR) -I $(BUS_DIR) -I $(TB_DIR)

# wb_ram is unused (local data_memory is the CPU RAM), so it is left out
SRC_FILES = $(wildcard $(SRC_DIR)/*/*.v $(SRC_DIR)/*.v) $(filter-out $(BUS_DIR)/wb_ram.v,$(wildcard $(BUS_DIR)/*.v))
# Main testbench (self-checking SoC bench)
TB_FILE = $(TB_DIR)/tb_cpu_top_wb_mac.v

# Bus testbenches compile against every bus source (wb_ram included)
BUS_SRCS = $(wildcard $(BUS_DIR)/*.v)
BUS_TBS = $(wildcard $(TB_DIR)/bus/tb_*.v)

# vvp always exits 0, so exit 1 if any log line has FAIL that is not "FAIL: 0" (awk: same on BSD and GNU)
CHECK_LOG = awk '/FAIL/ && !/FAIL: *0/ {bad=1} END {exit bad}' $(1)

# SORT SoC testbench (CPU programs the sorter; loads program_sort.hex from the repo root)
SORT_TB_FILE = $(TB_DIR)/tb_cpu_top_wb_sort.v
SORT_OUT = $(BUILD_DIR)/cpu_sort_tb.out

# Output executable
OUT = $(BUILD_DIR)/cpu_tb.out

# Default target
all: compile run sort

# Create build directory if it doesn't exist
$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

# Compile Verilog sources
compile: $(BUILD_DIR) $(SRC_FILES) $(TB_FILE)
	@echo "Compiling hardware sources..."
	$(IVERILOG) $(IFLAGS) -o $(OUT) $(SRC_FILES) $(TB_FILE)
	@echo "Compilation successful!"

# Run simulation
run: compile
	@echo "Running simulation..."
	@$(VVP) $(OUT) | tee $(BUILD_DIR)/cpu_tb.log
	@$(call CHECK_LOG,$(BUILD_DIR)/cpu_tb.log) || { echo "SoC testbench FAILED"; exit 1; }

# Compile and run the SORT SoC testbench, fail on any FAIL
sort: $(BUILD_DIR) $(SRC_FILES) $(SORT_TB_FILE)
	@echo "Running SORT SoC simulation..."
	$(IVERILOG) $(IFLAGS) -o $(SORT_OUT) $(SRC_FILES) $(SORT_TB_FILE)
	@$(VVP) $(SORT_OUT) | tee $(BUILD_DIR)/cpu_sort_tb.log
	@$(call CHECK_LOG,$(BUILD_DIR)/cpu_sort_tb.log) || { echo "SORT SoC testbench FAILED"; exit 1; }

# Run every bus testbench, stop at the first failure
bus: $(BUILD_DIR)
	@for tb in $(BUS_TBS); do \
		name=$$(basename $$tb .v); \
		echo "== $$name"; \
		$(IVERILOG) $(IFLAGS) -s $$name -o $(BUILD_DIR)/$$name.out $(BUS_SRCS) $$tb || exit 1; \
		$(VVP) $(BUILD_DIR)/$$name.out | tee $(BUILD_DIR)/$$name.log; \
		$(call CHECK_LOG,$(BUILD_DIR)/$$name.log) || { echo "$$name FAILED"; exit 1; }; \
	done; \
	echo "All bus testbenches passed."

# Unit benches; top is the first module in the file, and printing neither PASS nor FAIL is a failure
STAGE_TBS = $(wildcard $(TB_DIR)/stage/*/*.v)
stage: $(BUILD_DIR)
	@for tb in $(STAGE_TBS); do \
		name=$$(basename $$tb .v); \
		top=$$(awk '/^module/ {sub(/[^A-Za-z0-9_].*/, "", $$2); print $$2; exit}' $$tb); \
		echo "== $$name"; \
		$(IVERILOG) $(IFLAGS) -s $$top -o $(BUILD_DIR)/$$name.out $(SRC_DIR)/*/*.v $$tb || exit 1; \
		$(VVP) $(BUILD_DIR)/$$name.out | tee $(BUILD_DIR)/$$name.log; \
		grep -qE 'PASS|FAIL' $(BUILD_DIR)/$$name.log && $(call CHECK_LOG,$(BUILD_DIR)/$$name.log) || { echo "$$name FAILED"; exit 1; }; \
	done; \
	echo "All stage testbenches passed."

# Clean build artifacts
clean:
	@echo "Cleaning up..."
	rm -rf $(BUILD_DIR)
	rm -f *.vcd

.PHONY: all compile run sort bus stage clean
