`timescale 1ns / 1ps
module counter_tb;
    logic clk = 0, rst_n = 0, enable = 0;
    logic [3:0] count;
    int failures = 0;

    counter #(.WIDTH(4)) dut (.clk, .rst_n, .enable, .count);
    always #5 clk = ~clk;

    task automatic check(input int number, input logic condition, input string name);
        if (condition) $display("ok %0d - %s", number, name);
        else begin
            $display("not ok %0d - %s", number, name);
            failures++;
        end
    endtask

    initial begin
        $display("1..3");
        #12 rst_n = 1;
        check(1, count == 0, "reset clears the counter");
        enable = 1;
        repeat (5) @(posedge clk);
        #1 check(2, count == 5, "counts enabled clock edges");
        repeat (11) @(posedge clk);
        #1 check(3, count == 0, "wraps at 2**WIDTH");
        if (failures != 0) $fatal(1, "%0d checks failed", failures);
        $finish;
    end
endmodule
